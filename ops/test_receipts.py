import io
import os
from zipfile import ZipFile
from datetime import date
from unittest import TestCase, mock
from zoneinfo import ZoneInfo

import receipts as app


ZONE = ZoneInfo('UTC')
SOURCE = dict(workflow='sample.yml', branch='stable', step='Inspect', offset=1,
              date_prefix='DAY=', rules=[dict(match=['DEFER=true', 'STATE=waiting'],
                                             label='Review', reason='Awaiting input.')],
              filename='receipt.txt', folder='notes', header='{label} {day} for {date}')
CONFIG = dict(root=['sample'], suffix='.bin', marker='managed', pending='{reason}',
              recovered='{count} received', history='Activity')
LOG = '\n'.join('2024-12-31T14:20:12.56Z '+line for line in
                ['DAY=2024-12-31', 'DEFER=true', 'STATE=waiting', 'untrusted text'])
DAY = date(2025, 1, 1)


class ReceiptTests(TestCase):
    def test_exact_match_and_timezone(self):
        for invalid in (LOG.replace('DEFER=true', 'echo DEFER=true'), LOG.replace('waiting', 'ready'),
                        LOG+'\n'+LOG.replace('2024-12-31','2024-12-30')):
            self.assertIsNone(app.classify(invalid,SOURCE,ZONE))
        event = app.classify(LOG,SOURCE,ZoneInfo('Pacific/Auckland'))
        self.assertEqual(event[1].date(),DAY)
        self.assertEqual(event[0],date(2024,12,31))

    def test_history_selection_and_offset(self):
        run = dict(id=32,run_attempt=2,updated_at='2024-12-31T14:22:50Z',head_branch='stable',
                   event='schedule',status='completed',conclusion='success')
        step = dict(name='Inspect',conclusion='success')
        job = dict(id=44,conclusion='success',steps=[step])
        history = [run,dict(run,status='queued'),dict(run,head_branch='other'),dict(run,event='pull_request')]
        with mock.patch.object(app, 'job_log', return_value=LOG), \
                mock.patch.object(app,'api',side_effect=[dict(workflow_runs=history),dict(jobs=[job])]):
            items = list(app.events(SOURCE,ZONE,DAY,DAY))
        self.assertEqual(len(items),1)
        self.assertEqual(items[0][0],DAY)
        self.assertEqual(items[0][1][1:3],(32,2))
        with mock.patch.object(app,'api',side_effect=[dict(workflow_runs=history),dict(jobs=[job])]):
            self.assertEqual(list(app.events(dict(SOURCE,unless_success='Inspect'),ZONE,DAY,DAY)),[])

    @mock.patch.dict(os.environ,GITHUB_SERVER_URL='https://example.invalid',GITHUB_REPOSITORY='a/b')
    def test_single_note_updates_without_copying_logs(self):
        day,ts,label,reason = app.classify(LOG,SOURCE,ZONE)
        entries = [(DAY,(ts,17,1,day,label,reason)),(DAY,(ts,19,1,day,label,reason))]
        dav = mock.Mock()
        dav.files.return_value = {}
        dav.read.return_value = None
        self.assertEqual(app.reconcile(dav,CONFIG,SOURCE,entries+entries),1)
        path, initial = dav.write.call_args.args
        self.assertEqual(path,['sample','2025-01-01','notes','receipt.txt'])
        self.assertEqual(initial.count(b'/actions/runs/'),2)
        self.assertNotIn(b'untrusted',initial)
        dav.read.return_value = initial
        app.reconcile(dav,CONFIG,SOURCE,entries)
        dav.write.assert_called_once()
        dav.files.return_value = {'file.bin':5, 'empty.bin':0, 'other.txt':7}
        app.reconcile(dav,CONFIG,SOURCE,entries)
        self.assertIn(b'1 received',dav.write.call_args.args[1])
        dav.read.return_value = None
        self.assertEqual(app.reconcile(dav,CONFIG,SOURCE,entries),0)
        dav.read.return_value = b'user file'
        with self.assertRaises(ValueError):
            app.reconcile(dav,CONFIG,SOURCE,entries)
        self.assertEqual(dav.write.call_count,2)


    @mock.patch.dict(os.environ, GITHUB_REPOSITORY='a/b')
    @mock.patch('receipts.time.sleep')
    def test_fallback_reads_only_the_selected_job(self, sleep):
        archive = io.BytesIO()
        with ZipFile(archive, 'w') as bundle:
            bundle.writestr('1_Check.txt', LOG)
            bundle.writestr('2_Other.txt', 'wrong')
        failure = app.ReceiptError('HTTP 404')
        with mock.patch.object(app, 'gh', side_effect=[failure,archive.getvalue()]):
            self.assertEqual(app.job_log(4,1,dict(id=12,name='Check')), LOG)
        lines = '\n'.join('Job\tStep\t'+line for line in LOG.splitlines())
        with mock.patch.object(app, 'gh', side_effect=[failure,failure,lines.encode()]):
            self.assertEqual(app.job_log(4,1,dict(id=12,name='Check')), LOG)
