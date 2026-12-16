# urls.py — the --integrate URL layer: the release-URL classifier, the
# release-API asset lookup and the update-source auto-setup the install URL
# triggers. Pure decision logic over URL shape plus the per-app config
# writes; the downloads live in updaters, the verbs in
# commands/integrate.py.
#
# Derived from GearLever (c) mijorus, GPL-3.0.

import fnmatch
import logging
from urllib.parse import quote, unquote, urlsplit

from .. import net
from ..ini_config import Config


def _is_url(value: str) -> bool:
    return value.lower().startswith(('http://', 'https://'))


def _has_c0_control(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in value)


def _clean_version_tag(value) -> str:
    """A release tag stripped of surrounding whitespace, or '' when it is
    empty or carries a C0/DEL control character (a tag from a URL or a
    release API must never inject a newline or desktop-entry key)."""
    text = str(value or '').strip()
    if not text or _has_c0_control(text):
        return ''
    return text


def _valid_release_filename(value: str) -> bool:
    return (bool(value) and value not in ('.', '..')
            and not _has_c0_control(value))


def _normalized_host(parts) -> str:
    """`parts`' host lower-cased with no trailing dot.

    Rejects userinfo, malformed ports and any non-default port; an explicit
    default port (443 for https, 80 for http) is accepted. Raises
    ValueError with a human-readable reason."""
    if parts.username is not None or parts.password is not None:
        raise ValueError('userinfo in URLs is not allowed')
    try:
        port = parts.port
    except ValueError as e:
        raise ValueError(f'invalid URL port: {e}') from e
    default_port = 443 if parts.scheme == 'https' else 80
    if port is not None and port != default_port:
        raise ValueError(f'non-default URL port {port} is not allowed')
    hostname = parts.hostname
    if not hostname:
        raise ValueError('URL has no host')
    host = hostname.lower().rstrip('.')
    if not host:
        raise ValueError('URL has no host')
    return host


def _parse_http_url(url: str):
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ('http', 'https'):
        return None
    try:
        host = _normalized_host(parts)
    except ValueError:
        return None
    return parts, host


def _release_download_url_data(url: str):
    """Parse any host's release download URL into
    {'host','owner','repo','tag','filename'}, or None if it isn't one.

    Shape: <scheme>://<host>/<owner>/<repo>/releases/download/<tag>/<file>.
    The filename is percent-decoded for matching against release API asset
    names while the raw URL stays untouched for the download. `host` is
    normalized (lower-case, no trailing dot, default port removed)."""
    parsed = _parse_http_url(url)
    if parsed is None:
        return None
    parts, host = parsed
    paths = parts.path.split('/')
    if len(paths) < 7 or paths[3] != 'releases' or paths[4] != 'download':
        return None
    owner, repo = paths[1], paths[2]
    tag = _clean_version_tag(unquote(paths[5]))
    filename = unquote(paths[6])
    if not owner or not repo or not tag \
            or not _valid_release_filename(filename):
        return None
    return {'host': host, 'owner': owner, 'repo': repo,
            'tag': tag, 'filename': filename}


def _github_release_url_data(url: str):
    """Parse a GitHub release download URL into
    {'owner','repo','tag','filename'}, or None if it isn't one.

    Shape: https://github.com/<owner>/<repo>/releases/download/<tag>/<file>"""
    data = _release_download_url_data(url)
    if not data or data['host'] != 'github.com':
        return None
    return {k: data[k] for k in ('owner', 'repo', 'tag', 'filename')}


def _classify_integrate_url(url: str):
    """Route a pasted --integrate URL to its download/verify path
    (first match wins; a documented deviation from the strict digest rule
    used by --update, see CONTRACT.md):

    1. github.com /releases/download/  -> ('github',  <github src>, sha256)
    2. any host, path ends in .zsync   -> ('zsync',   {'url': url})
    3. host gitlab.com                 -> ('gitlab',  ...)
    4. host codeberg.org               -> ('codeberg', ...)
    5. other host /releases/download/  -> ('forgejo', ...)
    6. anything else                   -> ('static',  {'url': url})

    Hosts are normalized (case, trailing dot, explicit default port) before
    classification. Userinfo, non-default ports and a malformed release
    tag/filename raise ValueError (the commands turn that into an
    OperationError): a known provider URL is never downgraded to a
    reduced-assurance static download."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return 'static', {'url': url}
    if parts.scheme not in ('http', 'https'):
        return 'static', {'url': url}

    host = _normalized_host(parts)
    paths = parts.path.split('/')
    is_release_download = (len(paths) >= 7 and paths[3] == 'releases'
                           and paths[4] == 'download')

    github = _github_release_url_data(url)
    if github:
        # the tag parsed from the URL is a real version, and it travels
        # with the classification: apply_release_version uses it when the
        # download carries no X-AppImage-Version of its own
        return 'github', dict(github, version=github['tag'])
    if host == 'github.com' and is_release_download:
        raise ValueError('invalid release tag or filename in URL')

    if parts.path.endswith('.zsync'):
        return 'zsync', {'url': url}

    owner = paths[1] if len(paths) > 1 else ''
    repo = paths[2] if len(paths) > 2 else ''
    filename = unquote(paths[-1])
    if filename and not _valid_release_filename(filename):
        raise ValueError('invalid release filename in URL')

    if host == 'gitlab.com' and owner and repo:
        return 'gitlab', {'repo_url': f'https://gitlab.com/{owner}/{repo}',
                          'repo': f'{owner}/{repo}', 'filename': filename}

    if host == 'codeberg.org' and owner and repo:
        return 'codeberg', {'repo': f'{owner}/{repo}', 'filename': filename}

    if is_release_download:
        forgejo = _release_download_url_data(url)
        if not forgejo:
            raise ValueError('invalid release tag or filename in URL')
        return 'forgejo', {
            'repo_url': f'https://{forgejo["host"]}/{forgejo["owner"]}/'
                        f'{forgejo["repo"]}',
            'repo': f'{forgejo["owner"]}/{forgejo["repo"]}',
            'filename': forgejo['filename']}

    return 'static', {'url': url}


def _glob_for_version(filename: str, version: str) -> str:
    """`filename` with the release `version` (tag minus a leading 'v')
    substituted by `*`, so a future release still matches. When the
    version isn't part of the name the exact filename is kept."""
    version = _clean_version_tag(version)
    if version[:1] in ('v', 'V'):
        version = version[1:]
    if version:
        return filename.replace(version, '*', 1)
    return filename


def _update_source_chosen(el) -> bool:
    """True when the user already chose an update source (never clobber)."""
    return bool(Config.get_app_update_config(el).get('manager'))


def _auto_set_github_source(el, src: dict):
    """Prepopulate the per-app GithubUpdater config from the install URL,
    unless the user already chose a source."""
    with Config.transaction():
        if _update_source_chosen(el):
            return

        Config.set_app_update_config(el, 'GithubUpdater', {
            'repo': f'{src["owner"]}/{src["repo"]}',
            'repo_filename': _glob_for_version(src['filename'], src['tag']),
            'allow_prereleases': 'false',
        })
    logging.info('auto-configured GithubUpdater source for %s', el.name)


def _auto_set_static_source(el, url: str):
    """Auto-populate a StaticFileUpdater source (a plain URL or .zsync)."""
    with Config.transaction():
        if _update_source_chosen(el):
            return
        Config.set_app_update_config(el, 'StaticFileUpdater', {'url': url})
    logging.info('auto-configured StaticFileUpdater source for %s', el.name)


def _auto_set_gitlab_source(el, repo_url: str, pattern: str):
    with Config.transaction():
        if _update_source_chosen(el):
            return
        Config.set_app_update_config(el, 'GitlabUpdater', {
            'repo_url': repo_url,
            'repo_filename': pattern,
        })
    logging.info('auto-configured GitlabUpdater source for %s', el.name)


def _auto_set_codeberg_source(el, repo: str, pattern: str):
    with Config.transaction():
        if _update_source_chosen(el):
            return
        Config.set_app_update_config(el, 'CodebergUpdater', {
            'repo': repo,
            'repo_filename': pattern,
            'allow_prereleases': 'false',
        })
    logging.info('auto-configured CodebergUpdater source for %s', el.name)


def _auto_set_forgejo_source(el, repo_url: str, pattern: str):
    with Config.transaction():
        if _update_source_chosen(el):
            return
        Config.set_app_update_config(el, 'ForgejoUpdater', {
            'repo_url': repo_url,
            'repo_filename': pattern,
            'allow_prereleases': 'false',
        })
    logging.info('auto-configured ForgejoUpdater source for %s', el.name)


def _auto_set_source(el, kind: str, info: dict):
    """Apply the auto-source matching a classified URL (no-op when the
    user already chose one)."""
    if kind == 'github':
        _auto_set_github_source(el, info)
    elif kind == 'gitlab':
        _auto_set_gitlab_source(el, info['repo_url'], info['pattern'])
    elif kind == 'codeberg':
        _auto_set_codeberg_source(el, info['repo'], info['pattern'])
    elif kind == 'forgejo':
        _auto_set_forgejo_source(el, info['repo_url'], info['pattern'])
    else:  # 'zsync' / 'static': the exact URL the user pasted
        _auto_set_static_source(el, info['url'])


def _release_api_url(kind: str, info: dict) -> str:
    """The release-list API endpoint for the gitlab/codeberg/forgejo
    cases, mirroring the matching updater's request shape."""
    if kind == 'gitlab':
        return ('https://gitlab.com/api/v4/projects/'
                f'{quote(info["repo"], safe="")}/releases')
    if kind == 'codeberg':
        return (f'https://codeberg.org/api/v1/repos/{info["repo"]}'
                '/releases?pre-release=exclude&draft=exclude')
    host = info['repo_url'][len('https://'):].split('/', 1)[0]
    return f'https://{host}/api/v1/repos/{info["repo"]}/releases/latest'


def _lookup_release_asset(kind: str, info: dict):
    """Look the release asset up through the host's release API.

    Returns {'url','tag','size','filename'} or None. A network error or a
    release without a matching asset falls back to a static install."""
    try:
        data = net.fetch_json(_release_api_url(kind, info))
    except net.NetworkError as e:
        logging.error('%s release lookup failed: %s', kind, e)
        return None

    if kind == 'gitlab':
        release = data[0] if data else None
        assets = release.get('assets', {}).get('links', []) if release else []
        url_key, size_key = 'direct_asset_url', None
    else:
        release = data[0] if isinstance(data, list) and data else data
        assets = release.get('assets', []) if isinstance(release, dict) else []
        url_key, size_key = 'browser_download_url', 'size'
    if not release:
        return None

    tag = _clean_version_tag(release.get('tag_name'))
    if not tag:
        logging.error('%s release has no valid tag name', kind)
        return None
    pattern = _glob_for_version(info['filename'], tag)
    asset = next((a for a in assets
                  if fnmatch.fnmatch(a.get('name', ''), pattern)), None)
    if not asset or not asset.get(url_key):
        return None
    return {'url': asset[url_key], 'tag': tag, 'filename': info['filename'],
            'size': asset.get(size_key) if size_key else None}


def _as_url(value: str):
    """urlsplit(value) when the argument looks like a URL ('scheme://'),
    else None (a plain path, possibly one that does not exist)."""
    if '://' not in value:
        return None
    try:
        return urlsplit(value)
    except ValueError:
        return None


