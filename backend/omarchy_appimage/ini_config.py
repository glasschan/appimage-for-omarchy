# ini_config.py — per-app integration metadata (Python stdlib only).
#
# Derived from GearLever (c) mijorus, GPL-3.0.
#
# The config file lives in this plugin's own config directory. The on-disk
# section format ([app.<md5-of-file-path>] with name/file_path/
# default_exec_arguments keys) is kept identical to upstream.

import configparser
import hashlib
import logging
import os
from contextlib import contextmanager

from . import constants
from .settings import file_lock
from .utils import atomic_write


class Config:
    parser = configparser.ConfigParser(interpolation=None)
    _cache_key = None

    @classmethod
    def path(cls) -> str:
        return constants.app_config_path()

    @classmethod
    def _stat_key(cls, path: str):
        try:
            st = os.stat(path)
        except FileNotFoundError:
            return (path, None, None, None)
        except OSError as e:
            logging.debug('Could not stat %s: %s', path, e)
            return None
        return (path, st.st_mtime_ns, st.st_ctime_ns, st.st_size,
                getattr(st, 'st_ino', None))

    @classmethod
    @contextmanager
    def transaction(cls):
        """Exclusive cross-process lock for an apps.ini read-modify-write."""
        with file_lock(cls.path()):
            yield

    @classmethod
    def refresh(cls, force: bool = False):
        path = cls.path()
        key = cls._stat_key(path)
        if not force and key is not None and key == cls._cache_key:
            return
        parser = configparser.ConfigParser(interpolation=None)
        if key != (path, None, None, None):
            try:
                parser.read(path, encoding='utf-8')
            except Exception as e:
                logging.warning('Could not parse %s: %s', path, e)
        cls.parser = parser
        cls._cache_key = key

    @classmethod
    def write(cls):
        import io
        buf = io.StringIO()
        cls.parser.write(buf)
        logging.debug('Writing config to %s', cls.path())
        with file_lock(cls.path()):
            atomic_write(cls.path(), buf.getvalue().encode('utf-8'),
                         mode=0o600)
            cls._cache_key = cls._stat_key(cls.path())

    @staticmethod
    def get_app_hash(el) -> str:
        return hashlib.md5(el.file_path.encode()).hexdigest()

    @classmethod
    def get_app_config(cls, el) -> dict:
        cls.refresh()
        k = f'app.{cls.get_app_hash(el)}'
        if cls.parser.has_section(k):
            return dict(cls.parser[k])
        return {}

    @classmethod
    def delete_app_config(cls, el):
        with cls.transaction():
            cls.refresh(force=True)
            h = cls.get_app_hash(el)
            for section in (f'app.{h}', f'app.{h}.update_manager'):
                if cls.parser.has_section(section):
                    logging.debug('Deleting config section %s', section)
                    cls.parser.remove_section(section)
            cls.write()

    @classmethod
    def snapshot_app_config(cls, el) -> dict:
        """Capture `app.<md5>` and `app.<md5>.update_manager` for undo.

        Only the two sections belonging to this app are returned; every
        other section stays untouched in the file and is preserved by
        restore_app_config's refresh-modify-write."""
        cls.refresh()
        h = cls.get_app_hash(el)
        snapshot = {}
        for key, suffix in (('app', ''),
                            ('update_manager', '.update_manager')):
            section = f'app.{h}{suffix}'
            if cls.parser.has_section(section):
                snapshot[key] = dict(cls.parser[section])
        return snapshot

    @classmethod
    def restore_app_config(cls, el, snapshot: dict):
        """Restore a snapshot_app_config() result for this app only.

        Other apps' sections (and any non-app sections) in apps.ini are
        preserved because the parser is refreshed from disk under the
        transaction lock before the two owned sections are replaced."""
        if not isinstance(snapshot, dict):
            return
        with cls.transaction():
            cls.refresh(force=True)
            h = cls.get_app_hash(el)
            for key, suffix in (('app', ''),
                                ('update_manager', '.update_manager')):
                section = f'app.{h}{suffix}'
                if cls.parser.has_section(section):
                    cls.parser.remove_section(section)
                if key in snapshot and isinstance(snapshot[key], dict):
                    cls.parser[section] = {
                        str(k): str(v) for k, v in snapshot[key].items()}
            cls.write()

    @classmethod
    def iter_app_records(cls):
        """Yield (section_key, config_dict) for every `app.<md5>` record,
        skipping the `app.<md5>.update_manager` sibling sections.

        The section key is the md5 of the AppImage path, so this enumerates
        every integrated app regardless of the mutable desktop files.
        list_installed uses it to recover apps whose .desktop was clobbered
        by the app itself."""
        cls.refresh()
        parser = cls.parser
        for section in parser.sections():
            if not section.startswith('app.'):
                continue
            if section.endswith('.update_manager'):
                continue
            yield section, dict(parser[section])

    @classmethod
    def set_app_config(cls, el, data: dict):
        with cls.transaction():
            cls.refresh(force=True)
            h = cls.get_app_hash(el)
            data = dict(data)
            # el.name is the default only: on the update path the element IS
            # the downloaded file, so its name is the literal "update". A
            # caller that knows the real name (commit_install, from the
            # desktop entry it just wrote) passes it in `data` and it wins
            # here.
            data.setdefault('name', el.name)
            data['file_path'] = el.file_path
            cls.parser[f'app.{h}'] = data
            cls.write()

    # update-manager sections store the per-app update source chosen with
    # --set-update-source; the `manager` key names the UpdateManager class
    # (same on-disk layout as upstream).

    @classmethod
    def get_app_update_config(cls, el) -> dict:
        cls.refresh()
        k = f'app.{cls.get_app_hash(el)}.update_manager'
        if cls.parser.has_section(k):
            return dict(cls.parser[k])
        return {}

    @classmethod
    def set_app_update_config(cls, el, manager_name: str, data: dict):
        with cls.transaction():
            cls.refresh(force=True)
            h = cls.get_app_hash(el)
            k = f'app.{h}.update_manager'
            if cls.parser.has_section(k):
                cls.parser.remove_section(k)
            cls.parser.add_section(k)
            cls.parser[k]['manager'] = str(manager_name)
            for key, value in data.items():
                if isinstance(value, bool):
                    value = 'true' if value else 'false'
                cls.parser[k][key] = str(value)
            logging.debug('Writing update config %s: %s', k,
                          dict(cls.parser[k]))
            cls.write()

    @classmethod
    def delete_app_update_config(cls, el):
        with cls.transaction():
            cls.refresh(force=True)
            k = f'app.{cls.get_app_hash(el)}.update_manager'
            if cls.parser.has_section(k):
                cls.parser.remove_section(k)
            cls.write()
