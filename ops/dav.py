"""Small HTTPS WebDAV client for UTF-8 text files and shallow directory listings."""
from base64 import b64encode
from http.client import HTTPException, HTTPSConnection
from time import sleep
from urllib.parse import quote, unquote, urljoin, urlsplit
from xml.etree import ElementTree as ET

PROPERTIES = (b'<d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/>'
              b'<d:getcontentlength/></d:prop></d:propfind>')
MAX_BYTES = 4 * 1024 * 1024
TRANSIENT = {408, 409, 423, 425, 429, 500, 502, 503, 504}


class Dav:
    def __init__(self, endpoint, username, password):
        base = urlsplit(endpoint.strip())
        if (base.scheme != 'https' or not base.hostname or base.username is not None
                or base.query or base.fragment or not username or not password):
            raise ValueError('Invalid WebDAV settings')
        self.base = base
        self.auth = 'Basic ' + b64encode(f'{username}:{password}'.encode()).decode('ascii')

    def _path(self, parts):
        if isinstance(parts, str) or any(not s or s in ('.', '..') or '/' in s or '\\' in s
                                         or '\0' in s for s in parts):
            raise ValueError('Invalid path component')
        return self.base.path.rstrip('/') + '/' + '/'.join(quote(s, safe='') for s in parts)

    def _request(self, method, path, accepted, data=None, **headers):
        # A fresh connection per request also prevents automatic redirect following.
        headers['Authorization'] = self.auth
        for attempt in range(3):
            if attempt:
                sleep(2 ** (attempt - 1))
            conn = HTTPSConnection(self.base.hostname, self.base.port, timeout=35)
            try:
                conn.request(method, self._path(path), body=data, headers=headers)
                with conn.getresponse() as response:
                    status = response.status
                    if status in accepted:
                        body = response.read(MAX_BYTES + 1)
                        if len(body) > MAX_BYTES:
                            raise RuntimeError('Oversized WebDAV response')
                        return status, body
                    if status not in TRANSIENT:
                        raise RuntimeError(f'{method} failed (HTTP {status})')
            except (OSError, HTTPException):
                pass
            finally:
                conn.close()
        raise RuntimeError(f'{method} failed after retries')

    def ensure(self, directory):
        for length in range(1, len(directory) + 1):
            self._request('MKCOL', directory[:length], {201, 405})

    def files(self, directory):
        headers = {'Depth': '1', 'Content-Type': 'application/xml; charset=utf-8'}
        status, body = self._request('PROPFIND', directory, {207, 404}, PROPERTIES, **headers)
        if status == 404:
            return {}
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            raise RuntimeError('Invalid WebDAV listing') from None
        if root.tag != '{DAV:}multistatus':
            raise RuntimeError('Missing WebDAV multistatus')
        parent = self._path(directory).rstrip('/') + '/'
        files = {}
        for row in root.findall('{DAV:}response'):
            href = urlsplit(urljoin(parent, row.findtext('{DAV:}href', '')))
            if href.netloc and href.netloc != self.base.netloc:
                raise RuntimeError('Unexpected WebDAV origin')
            child = unquote(href.path, errors='strict').rstrip('/')
            if child == unquote(parent).rstrip('/'):
                continue
            prefix, _, name = child.rpartition('/')
            if prefix + '/' != unquote(parent) or not name or name in ('.', '..'):
                raise RuntimeError('Unexpected WebDAV resource path')
            for group in row.findall('{DAV:}propstat'):
                if group.findtext('{DAV:}status', '').split()[1:2] != ['200']:
                    continue
                prop = group.find('{DAV:}prop')
                if prop is None or prop.find('{DAV:}resourcetype/{DAV:}collection') is not None:
                    continue
                size = prop.findtext('{DAV:}getcontentlength', '')
                if size.isdecimal():
                    files[name] = int(size)
        return files

    def read(self, path):
        status, body = self._request('GET', path, {200, 404}, **{'Cache-Control': 'no-cache'})
        return body if status == 200 else None

    def write(self, path, data):
        if not isinstance(data, bytes) or len(data) > MAX_BYTES:
            raise ValueError('Expected a bounded byte string')
        self._request('PUT', path, {200, 201, 204}, data,
                      **{'Content-Type': 'text/plain; charset=utf-8'})
        for attempt in range(3):
            if attempt:
                sleep(2 ** (attempt - 1))
            if self.read(path) == data:
                return
        raise RuntimeError('WebDAV content verification failed')
