# provider_uninstall.py — app removal.
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.
#
# Containment-bound removal: recorded path or managed layout only, never
# directories or FIFOs, trash with delete fallback.

import logging
import os
import stat

from . import launch, trash
from .desktop_entry import DesktopEntry
from .ini_config import Config
from .install_writes import _user_applications_dir
from .provider_types import AppImageListElement, InstalledStatus
from .utils import extract_terminal_arguments


class UninstallMixin:
    def uninstall(self, el: AppImageListElement, force_delete=False,
                  remove_configuration=True):
        """Remove an integrated app.

        Upstream only trashes the AppImage and hard-deletes the .desktop
        file and icon; here all three artifacts go to the trash, with a
        delete fallback.

        The desktop entry is mutable, so a path taken from it (Icon=
        especially) is only removed when it is bound to this app: equal to
        the path recorded at install time in apps.ini, or inside the
        managed-folder layout (AppImage in the managed folder, desktop
        file in the user applications dir and tied to this image, icon in
        <managed folder>/.icons with a matching stem). Anything unbound is
        logged and skipped, and a refused AppImage never lets the desktop
        entry be trashed as a false success.

        Returns the structured outcome:
        `{'removed': [...], 'skipped': [...], 'errors': [{'path', 'error'}],
        'surviving': [paths still present], 'trashed': [{'original',
        'trashed'}]}`. `trashed` records only artifacts actually moved into
        the FreeDesktop Trash (force-delete and the delete fallback add no
        entries)."""
        logging.info('Removing %s', el.file_path)
        result = {'removed': [], 'skipped': [], 'errors': [],
                  'surviving': [], 'trashed': []}

        def _remember_surviving(path: str):
            if path and os.path.lexists(path) \
                    and path not in result['surviving']:
                result['surviving'].append(path)

        def _add_error(path: str, message: str):
            logging.warning('%s: %s', message, path)
            result['errors'].append({'path': path, 'error': message})
            _remember_surviving(path)

        def _remove(path: str):
            if not path:
                return 'missing', '', None
            try:
                st = os.lstat(path)
            except FileNotFoundError:
                return 'missing', '', None
            except OSError as e:
                return 'error', str(e), None
            # only regular files and symlinks qualify
            if not (stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):
                return 'refused', 'refusing to remove non-regular path', None
            trashed_path = None
            try:
                if force_delete:
                    os.remove(path)
                    return 'removed', '', None
                try:
                    trashed_path = trash.send_to_trash(path)
                except Exception as e:
                    logging.warning('Trashing %s failed (%s); removing it '
                                    'instead...', path, e)
                    os.remove(path)
                    trashed_path = None
            except OSError as e:
                return 'error', str(e), None
            return 'removed', '', trashed_path

        def _inside(real: str, container: str) -> bool:
            return bool(container) and \
                (real == container or real.startswith(container + os.sep))

        def _desktop_tied_to_app(desktop_path: str,
                                 appimage_real: str) -> bool:
            if not appimage_real:
                return False
            desktop_stem = os.path.splitext(
                os.path.basename(desktop_path))[0]
            app_stem = os.path.splitext(
                os.path.basename(appimage_real))[0]
            if desktop_stem != app_stem:
                return False
            try:
                entry = DesktopEntry(path=desktop_path)
            except Exception:
                return False
            tryexec = entry.getTryExec()
            if tryexec and os.path.realpath(tryexec) == appimage_real:
                return True
            parsed = launch.parse_entry_point_exec(entry.getExec())
            if parsed and parsed.get('image_path') \
                    and os.path.realpath(parsed['image_path']) == appimage_real:
                return True
            try:
                raw = extract_terminal_arguments(entry.getExec())
            except ValueError:
                return False
            executable = raw.get('executable') or ''
            return bool(executable) \
                and os.path.realpath(executable) == appimage_real

        app_config = Config.get_app_config(el)
        default_folder = os.path.realpath(
            self._get_appimages_default_destination_path())
        applications_dir = os.path.realpath(_user_applications_dir())
        appimage_path = el.file_path or ''
        real_appimage = os.path.realpath(appimage_path) if appimage_path else ''
        desktop_path = ((el.desktop_entry.getFileName()
                         if el.desktop_entry else None)
                        or el.desktop_file_path
                        or app_config.get('desktop_file_path') or '')

        recorded_appimage = (app_config.get('appimage_path')
                             or app_config.get('file_path') or '')
        appimage_bound = bool(appimage_path) and (
            (bool(recorded_appimage)
             and real_appimage == os.path.realpath(recorded_appimage))
            or _inside(real_appimage, default_folder))

        # Refuse an unbound AppImage BEFORE touching anything: a foreign
        # launcher's desktop entry must never be trashed in its place.
        if appimage_path and not appimage_bound:
            message = 'not removing unbound AppImage path'
            logging.warning('%s: %s', message, appimage_path)
            result['errors'].append({'path': appimage_path, 'error': message})
            _remember_surviving(appimage_path)
            _remember_surviving(desktop_path)
            return result

        # 1) the AppImage: recorded path or inside the managed folder
        if appimage_path:
            status, message, trashed_path = _remove(appimage_path)
            if status == 'removed':
                result['removed'].append(appimage_path)
                if trashed_path:
                    result['trashed'].append({
                        'original': appimage_path, 'trashed': trashed_path})
            elif status in ('refused', 'error'):
                _add_error(appimage_path, message or
                           'could not remove AppImage')
                _remember_surviving(desktop_path)
                return result

        # 2) the .desktop file: recorded path, or in user applications and
        #    actually tied to this AppImage (plugin-owned layout)
        if desktop_path:
            real = os.path.realpath(desktop_path)
            recorded_desktop = app_config.get('desktop_file_path') or ''
            desktop_bound = (
                (bool(recorded_desktop)
                 and real == os.path.realpath(recorded_desktop))
                or (_inside(real, applications_dir)
                    and _desktop_tied_to_app(desktop_path, real_appimage)))
            if desktop_bound:
                status, message, trashed_path = _remove(desktop_path)
                if status == 'removed':
                    result['removed'].append(desktop_path)
                    if trashed_path:
                        result['trashed'].append({
                            'original': desktop_path,
                            'trashed': trashed_path})
                elif status in ('refused', 'error'):
                    _add_error(desktop_path, message or
                               'could not remove desktop file')
            elif os.path.lexists(desktop_path):
                _add_error(desktop_path,
                           'not removing unbound desktop file')

        # 3) the icon, only when tied to this app's entry: recorded path,
        #    or inside <managed folder>/.icons with the desktop id's stem.
        #    A stale record (its .desktop file is gone) has no entry to
        #    read: the icon path recorded at install time is used instead.
        entry_icon = el.desktop_entry.getIcon() if el.desktop_entry else ''
        recorded_icon = app_config.get('icon_path') or ''
        icons_dir = os.path.join(default_folder, '.icons')
        desktop_stem = os.path.splitext(
            os.path.basename(desktop_path or ''))[0]
        seen_icons = set()
        for icon in (entry_icon, recorded_icon):
            if not icon or '/' not in icon or icon in seen_icons:
                continue
            seen_icons.add(icon)
            real = os.path.realpath(icon)
            stem_matches = (desktop_stem
                            == os.path.splitext(
                                os.path.basename(real))[0])
            bound = ((bool(recorded_icon)
                      and real == os.path.realpath(recorded_icon))
                     or (_inside(real, icons_dir) and stem_matches))
            if not bound:
                logging.warning('not removing unbound icon path: %s', icon)
                continue
            status, message, trashed_path = _remove(icon)
            if status == 'removed':
                result['removed'].append(icon)
                if trashed_path:
                    result['trashed'].append({
                        'original': icon, 'trashed': trashed_path})
            elif status == 'refused':
                logging.warning('refusing to remove non-regular icon '
                                'path: %s', icon)
                result['skipped'].append(icon)
            elif status == 'error':
                _add_error(icon, message or 'could not remove icon')

        if remove_configuration and not result['errors']:
            # delete_app_config removes the app section and its
            # .update_manager sibling in one write.
            Config.delete_app_config(el)

        if not result['errors']:
            el.set_installed_status(InstalledStatus.NOT_INSTALLED)
        return result
