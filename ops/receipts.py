"""Reconcile completed jobs with text receipts in a private WebDAV collection."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

from dav import Dav, ReceiptError

STAMP = re.compile(r'^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?Z (.*)$')


def gh(*args):
    env = {k: os.environ[k] for k in ('PATH', 'HOME', 'GH_TOKEN')}
    try:
        return subprocess.check_output(['gh', *args], env=env, timeout=60, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as exc:
        status = re.search(rb'HTTP (\d{3})\b', exc.stderr or b'')
        code = 'HTTP ' + status[1].decode() if status else 'exit ' + str(exc.returncode)
        raise ReceiptError(code) from None
    except subprocess.TimeoutExpired:
        raise ReceiptError('timeout') from None


def api(path):
    url = f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/{path}"
    for attempt in range(3):
        try:
            return json.loads(gh('api', url))
        except (ReceiptError, ValueError):
            if attempt == 2:
                raise ReceiptError('Run history unavailable') from None
            time.sleep(2 ** attempt)


def job_log(run_id, attempt, job):
    """Try the job export and the run archive without persisting log data."""
    repo = os.environ['GITHUB_REPOSITORY']
    prefix = f'repos/{repo}/actions'
    job_id = int(job['id'])
    errors = []
    try:
        raw = gh('api', f'{prefix}/jobs/{job_id}/logs')
        if raw.strip():
            return raw.decode('utf-8-sig', errors='replace')
    except ReceiptError as exc:
        errors.append(str(exc))
    time.sleep(1)
    try:
        raw = gh('api', f'{prefix}/runs/{run_id}/attempts/{attempt}/logs')
        with ZipFile(io.BytesIO(raw)) as bundle:
            name = job['name'].replace('/', '').replace(':', '')
            paths = [p for p in bundle.namelist() if '/' not in p and p.endswith(f'_{name}.txt')]
            if len(paths) == 1:
                return bundle.read(paths[0]).decode('utf-8-sig', errors='replace')
    except ReceiptError as exc:
        errors.append(str(exc))
    except BadZipFile:
        errors.append('invalid archive')
    time.sleep(2)
    try:
        raw = gh('run', 'view', '--repo', repo, '--job', str(job_id), '--log')
        lines = raw.decode('utf-8-sig', errors='replace').splitlines()
        output = [line.split('\t', 2)[2].lstrip('\ufeff') for line in lines if line.count('\t') >= 2]
        if output:
            return '\n'.join(output)
    except ReceiptError as exc:
        errors.append(str(exc))
    raise ReceiptError('Log unavailable: ' + ', '.join(errors)) from None


def classify(log, source, zone):
    """Read only unambiguous dates. All display text comes from trusted configuration."""
    lines = [m.groups() for row in log.splitlines() if (m := STAMP.fullmatch(row))]
    pattern = re.compile(re.escape(source['date_prefix']) + r'(\d{4}-\d\d-\d\d)')
    dates = {m[1] for _, row in lines if (m := pattern.fullmatch(row))}
    if len(dates) != 1:
        return None
    day = date.fromisoformat(dates.pop())
    for rule in source['rules']:
        checks = [re.compile(expr) for expr in rule['match']]
        stamps = [next((ts for ts, row in lines if check.fullmatch(row)), None) for check in checks]
        if stamps and all(stamps):
            checked = datetime.fromisoformat(max(stamps)+'+00:00').astimezone(zone)
            return day, checked, rule['label'], rule['reason']
    return None


def events(source, zone, start, today):
    # Bound the history window. Include overnight runs and delayed completions.
    since = start - timedelta(days=source['offset']+2)
    route = f"workflows/{source['workflow']}/runs?status=completed&per_page=100&created=%3E%3D{since}"
    runs = api(route)['workflow_runs']
    for run in runs:
        if (run['event'] not in ('schedule', 'workflow_dispatch') or
                run['head_branch'] != source['branch'] or run['status'] != 'completed' or
                run['conclusion'] not in ('success','failure')):
            continue
        run_id, attempt = int(run['id']), int(run['run_attempt'])
        if datetime.fromisoformat(run['updated_at']).astimezone(zone).date() < start - timedelta(days=source['offset']):
            continue
        jobs = api(f'runs/{run_id}/attempts/{attempt}/jobs?per_page=100')['jobs']
        for job in jobs:
            if job['conclusion'] not in ('failure', 'success'):
                continue
            if any(s['name'] == source.get('unless_success') and s['conclusion'] == 'success'
                   for s in job.get('steps', [])):
                continue
            if not any(s['name'] == source['step'] and s['conclusion'] in ('success','failure')
                       for s in job.get('steps', [])):
                continue
            log = job_log(run_id, attempt, job)
            match = classify(log, source, zone)
            if match:
                day, checked, label, reason = match
                delivery = day + timedelta(days=source['offset'])
                if start <= delivery <= today:
                    yield delivery, (checked, run_id, attempt, day, label, reason)


def render(config, source, delivery, items, count):
    _, _, _, day, label, reason = items[-1]
    fields = dict(date=delivery, day=day, label=label, reason=reason, count=count)
    header = source['header'].format(**fields)
    state = config['recovered'] if count else config['pending']
    lines = [header, '', state.format(**fields), '', config['history']]
    for stamp, run, attempt, _, _, reason in items:
        link = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{run}"
        if attempt > 1:
            link += f'/attempts/{attempt}'
        lines.extend([f'{stamp:%Y-%m-%d %H:%M}  {reason}', link, ''])
    lines.extend([source.get('footer',''), '', config['marker']])
    return ('\n'.join(lines)+'\n').encode('utf-8-sig')


def reconcile(dav, config, source, entries):
    groups = defaultdict(set)
    for delivery, event in entries:
        groups[delivery].add(event)
    verified = 0
    for delivery, items in groups.items():
        folder = [*config['root'], delivery.isoformat(), source['folder']]
        path = folder + [source['filename']]
        files = dav.files(folder)
        count = sum(1 for name, size in files.items() if size > 0 and name.lower().endswith(config['suffix']))
        old = dav.read(path)
        if count and old is None:
            continue
        if old is not None and not old.endswith((config['marker']+'\n').encode('utf-8')):
            if hashlib.sha256(old).hexdigest() not in config.get('adopt', []):
                raise ValueError('Unmanaged document')
        content = render(config, source, delivery, sorted(items), count)
        if old != content:
            if old is None:
                dav.ensure(folder)
            dav.write(path, content)
        verified += 1
    return verified


def main():
    config = json.loads(os.environ['RECEIPT_PROFILE'])
    zone = ZoneInfo(config['zone'])
    today = datetime.now(zone).date()
    start = max(date.fromisoformat(config['first']), today - timedelta(days=config['lookback']))
    dav = Dav(os.environ['DAV_ENDPOINT'], os.environ['DAV_USER'], os.environ['DAV_PASSWORD'],
              read_hosts=config.get('read_hosts', ()))
    verified = failed = 0
    for source in config['sources']:
        try:
            verified += reconcile(dav, config, source, events(source, zone, start, today))
        except ReceiptError as exc:
            print(f'Check failed ({exc}).', file=sys.stderr)
            failed += 1
        except Exception as exc:
            # Exception text, paths and response bodies can contain private data.
            print(f'Check failed ({type(exc).__name__}).', file=sys.stderr)
            failed += 1
    if failed or (os.getenv('REQUIRE_MATCH') == 'true' and not verified):
        return 1
    print('Reconciliation complete.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        sys.exit(f'Configuration or service unavailable ({type(exc).__name__}).')
