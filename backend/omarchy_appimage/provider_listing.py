# provider_listing.py — listing, stale records, running-process
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.
# bookkeeping and ELF/type probes.
#
# A mixin `AppImageProvider` composes. Methods that belong to other
# responsibilities (destination paths, version reads) are resolved through
# `self` at runtime.

import filecmp
import logging
import os
import shlex
import sys
from types import SimpleNamespace

from . import constants, elf, launch, settings
from .desktop_entry import DesktopEntry
from .ini_config import Config
from .install_writes import _install_lock
from .provider_types import AppImageListElement, InstalledStatus, InternalError
from .utils import extract_terminal_arguments, is_app_running


class ListingMixin:
    @staticmethod
    def _recorded_exec_arguments(record) -> str:
        """The Exec arguments recorded at install time (apps.ini's
        `default_exec_arguments`), or '' when the record carries none.

        The recorded value is a plain space-joined argument list, so it is
        read back with shlex.split — the desktop field codes (%f %F %u %U
        %i %c %k) stay VERBATIM; stripping them is the UI's job."""
        default_args = (record or {}).get('default_exec_arguments', '') or ''
        if not default_args.strip():
            return ''
        try:
            return shlex.join(shlex.split(default_args))
        except ValueError as e:
            logging.warning('could not parse recorded Exec arguments: %s', e)
            return ''

    def list_installed(self, repair: bool = False) -> list:
        """List integrated apps. Read-only by default: clobbered entries
        are recovered from apps.ini for display, but desktop/apps.ini
        repairs only run when the caller explicitly asks (`repair=True` or
        `repair_entries()`), never from the panel's 10 s poll.

        A repair pass runs under the plugin-wide install lock: it rewrites
        desktop entries and apps.ini records that installs also touch."""
        if not repair:
            return self._list_installed(repair=False)
        with _install_lock():
            return self._list_installed(repair=True)

    def _list_installed(self, repair: bool) -> list:
        self._repaired_this_pass = []
        default_folder_path = self._get_appimages_default_destination_path()
        manage_from_outside = settings.load_settings()[
            'manage_files_outside_default_folder']
        output = []

        # desktop_file_path -> recorded install config, scanned once. The
        # desktop entry is mutable (apps like VS Code forks rewrite their
        # own .desktop on first launch), so list here is desktop-driven but
        # can fall back to the paths recorded at install time in apps.ini.
        desktop_to_config = {}
        for _section_key, rec in Config.iter_app_records():
            dp = rec.get('desktop_file_path', '')
            if dp and dp not in desktop_to_config:
                desktop_to_config[dp] = rec

        # A record whose .desktop file is gone is invisible to the
        # desktop-driven scan below — and could never be removed either
        # (the CLI only resolves what this listing knows). Log it with the
        # orphaned AppImage path so the user can reclaim the file. Nothing
        # is deleted here: removal stays an explicit --remove.
        for desktop_path, rec in desktop_to_config.items():
            if os.path.exists(desktop_path):
                continue
            logging.warning(
                'stale integration record: the desktop file %s is gone; '
                'orphaned AppImage: %s (remove it with --remove %s)',
                desktop_path,
                rec.get('appimage_path', '') or rec.get('file_path', ''),
                os.path.basename(desktop_path))

        if not os.path.exists(self.user_desktop_files_path):
            return output

        for file_name in os.listdir(self.user_desktop_files_path):
            desktop_path = os.path.join(self.user_desktop_files_path,
                                        file_name)
            # FreeDesktop spec: a desktop entry's file name ends in .desktop
            # (backups, .desktop.disabled copies and caches are not entries).
            if not file_name.endswith('.desktop'):
                continue

            try:
                if not os.path.isfile(desktop_path):
                    continue

                entry = DesktopEntry(path=desktop_path)
                if not entry.getName():
                    continue

                recorded = desktop_to_config.get(desktop_path)
                exec_location = entry.getTryExec()
                # The entry-point shape (`env ... python main.py
                # --exec-with-scale <image> [args]`) is parsed by the launch
                # module, which recovers the image's own arguments verbatim.
                # Anything else (a legacy raw-image Exec, or an
                # app-clobbered entry) falls back to the heuristic
                # GearLever parser. A malformed clobbered Exec must not
                # prevent apps.ini recovery below.
                try:
                    entry_point = launch.parse_entry_point_exec(
                        entry.getExec())
                    if entry_point is not None:
                        exec_arguments = shlex.join(
                            entry_point['arguments'])
                        exec_env_variables = entry_point['env_variables']
                    else:
                        exec_command_data = extract_terminal_arguments(
                            entry.getExec())
                        exec_arguments = shlex.join(
                            exec_command_data['arguments'])
                        exec_env_variables = exec_command_data['env_vars']
                except ValueError as e:
                    logging.debug('%s: unparseable Exec: %s',
                                  desktop_path, e)
                    exec_arguments = ''
                    exec_env_variables = []
                recovered = False

                if not os.path.isfile(exec_location):
                    # Exec/TryExec point at a path that is gone, typically a
                    # mount-time binary whose /tmp/.mount_* dir was removed
                    # after the app quit. Recover from the install record if
                    # it still resolves.
                    recorded_appimage = (recorded or {}).get(
                        'appimage_path', '')
                    if (recorded_appimage
                            and os.path.isfile(recorded_appimage)
                            and self.can_install_file(recorded_appimage)):
                        recovered = True
                        exec_location = recorded_appimage
                        exec_arguments = self._recorded_exec_arguments(
                            recorded)
                        # env vars from the clobbered entry are unreliable;
                        # the repair below restores the standard ones
                        exec_env_variables = []
                    else:
                        logging.debug('%s skipped because %s does not exist',
                                      desktop_path, exec_location)
                        continue

                if not exec_arguments.strip():
                    # The current desktop entry carries no arguments: fall
                    # back to the ones recorded at install time.
                    exec_arguments = self._recorded_exec_arguments(recorded)

                exec_in_default_folder = os.path.isfile(os.path.join(
                    default_folder_path, os.path.basename(exec_location)))
                exec_in_folder = True if manage_from_outside \
                    else exec_in_default_folder
                app_version = self._get_app_version(
                    None, desktop_entry=entry)
                if not app_version and recorded:
                    app_version = recorded.get('version') or ''
                file_size = os.stat(exec_location).st_size

                if exec_in_folder and self.can_install_file(exec_location):
                    list_element = AppImageListElement(
                        name=entry.getName(),
                        desktop_file_path=desktop_path,
                        description=entry.getComment(),
                        version=(app_version or None),
                        installed_status=InstalledStatus.INSTALLED,
                        file_path=exec_location,
                        provider=self.name,
                        desktop_entry=entry,
                        trusted=True,
                        exec_arguments=exec_arguments,
                        env_variables=exec_env_variables,
                        size=file_size,
                    )
                    list_element.architecture = None
                    output.append(list_element)
                    # Repairs only touch plugin-owned entries: an apps.ini
                    # record is the ownership proof (a foreign desktop
                    # entry with a plausible TryExec is never rewritten).
                    if repair and recorded is not None:
                        if recovered:
                            self._repair_clobbered_desktop(desktop_path,
                                                           recorded)
                        self._repair_entry_point_dir(
                            desktop_path, recorded, entry, exec_location,
                            exec_arguments, exec_env_variables)
                else:
                    logging.debug('%s skipped because %s is not a '
                                  'supported file type',
                                  desktop_path, exec_location)

            except Exception as e:
                logging.warning('%s: %s', desktop_path, e)

        return output

    def repair_entries(self) -> list:
        """Explicit repair pass for clobbered / moved entry points.

        `list_installed()` stays read-only; callers that want the desktop
        and apps.ini repairs run them through this method (or
        `list_installed(repair=True)`). Runs under the install lock and
        returns the installed app elements."""
        return self.list_installed(repair=True)

    def repair_entries_report(self) -> dict:
        """Explicit repair pass under the install lock, with the desktop
        paths actually rewritten in this pass (`repaired`). `installed`
        carries the listing elements, same as `repair_entries()`."""
        with _install_lock():
            installed = self._list_installed(repair=True)
            repaired = list(getattr(self, '_repaired_this_pass', []) or [])
        return {'installed': installed, 'repaired': repaired}

    def list_stale_records(self) -> list:
        """Integration records whose .desktop file is gone.

        list_installed() is desktop-driven, so such a record is invisible
        there, and the CLI only resolves targets the listing knows. These
        elements are the explicit handle for an orphan: nothing is deleted
        automatically, the user has to ask with --remove <desktop id>."""
        stale = []
        for _section_key, rec in Config.iter_app_records():
            desktop_path = rec.get('desktop_file_path', '')
            if not desktop_path or os.path.exists(desktop_path):
                continue
            appimage_path = (rec.get('appimage_path', '')
                             or rec.get('file_path', ''))
            stale.append(AppImageListElement(
                name=rec.get('name', '') or os.path.basename(appimage_path),
                description='',
                provider=self.name,
                installed_status=InstalledStatus.INSTALLED,
                file_path=appimage_path,
                desktop_file_path=desktop_path,
                trusted=True,
                exec_arguments=self._recorded_exec_arguments(rec),
            ))
        return stale

    def _repair_clobbered_desktop(self, desktop_path: str, recorded: dict):
        """Point a clobbered .desktop's Exec/TryExec/Icon back at the
        recorded install paths, preserving every other field.

        Only called from list_installed() when the apps.ini fallback
        matched, and once per desktop path per provider instance, so the
        panel never spins on a self-clobbering entry."""
        if desktop_path in self._repaired_desktop_paths:
            return
        try:
            entry = DesktopEntry(path=desktop_path)
        except Exception as e:
            logging.warning('repair: could not read %s: %s', desktop_path, e)
            return

        appimage = recorded.get('appimage_path', '')
        icon = recorded.get('icon_path') or 'applications-other'
        default_args = recorded.get('default_exec_arguments', '') or ''
        try:
            args = shlex.split(default_args) if default_args.strip() else []
        except ValueError as e:
            logging.warning('repair: could not parse recorded Exec '
                            'arguments for %s: %s', desktop_path, e)
            return
        entry.TryExec = appimage
        # the scale-aware entry point, built by the ONE launch builder with
        # the CURRENT backend directory
        entry.Exec = launch.entry_point_exec_text(
            constants.backend_dir(), appimage, args,
            python_executable=sys.executable)
        # restore the version apps.ini recorded when the app clobbered the
        # desktop entry and dropped X-AppImage-Version
        recorded_version = recorded.get('version') or ''
        if recorded_version and not entry.get('X-AppImage-Version'):
            entry.set_custom('X-AppImage-Version', recorded_version)
        entry.Icon = icon
        entry.write_file(desktop_path)
        # persist the backend directory this Exec was built with (the same
        # key `_repair_entry_point_dir` reads), so the next listing does
        # not rewrite an already-correct entry. Full-record get-modify-set,
        # since Config replaces the whole app section.
        if recorded is not None:
            updated = dict(recorded)
            updated['launch_backend_dir'] = constants.backend_dir()
            Config.set_app_config(
                SimpleNamespace(file_path=appimage,
                                name=recorded.get('name', '') or ''),
                updated)
        self._repaired_desktop_paths.add(desktop_path)
        self._repaired_this_pass.append(desktop_path)
        logging.info('repaired clobbered desktop entry: %s', desktop_path)

    def _repair_entry_point_dir(self, desktop_path, recorded, entry,
                                appimage_path, exec_arguments,
                                env_variables):
        """Re-point an entry-point Exec at the CURRENT plugin backend
        directory.

        The directory recorded at integrate time (`launch_backend_dir` in
        apps.ini) is compared against constants.backend_dir() on every
        listing; a plugin update that moved the directory re-points the
        entry. Entries recorded before this key existed adopt the entry
        point on their next update or re-integrate. The re-point is
        persisted in the record; the per-instance set only guards a record
        write that keeps failing."""
        recorded_dir = (recorded or {}).get('launch_backend_dir') or ''
        if not recorded_dir:
            return
        current_dir = constants.backend_dir()
        if recorded_dir == current_dir and os.path.isfile(
                launch.entry_point_script(current_dir)):
            return
        if desktop_path in self._repaired_desktop_paths:
            return
        try:
            args = (shlex.split(exec_arguments)
                    if exec_arguments.strip() else [])
        except ValueError as e:
            logging.warning('entry-point repair: could not parse the '
                            'arguments of %s: %s', desktop_path, e)
            return
        try:
            entry.Exec = launch.entry_point_exec_text(
                current_dir, appimage_path, args,
                env_variables=list(env_variables or []))
            entry.write_file(desktop_path)
        except Exception as e:
            logging.warning('entry-point repair: could not rewrite %s: %s',
                            desktop_path, e)
            return
        self._repaired_desktop_paths.add(desktop_path)
        self._repaired_this_pass.append(desktop_path)
        if recorded is not None:
            updated = dict(recorded)
            updated['launch_backend_dir'] = current_dir
            Config.set_app_config(
                SimpleNamespace(file_path=appimage_path,
                                name=recorded.get('name', '') or ''),
                updated)
        logging.info('re-pointed desktop entry at the current plugin '
                     'directory: %s', desktop_path)

    def _integrated_appimage_paths(self) -> set:
        """Real paths of the AppImages this plugin owns.

        Read-only on purpose: `is_installed` also runs on the preview path,
        which must never write (CONTRACT.md). Ownership is proven either by
        a live apps.ini record (its desktop file still on disk) or by a
        desktop entry whose Exec parses as the plugin's own entry-point
        shape (`launch.parse_entry_point_exec`). A third-party desktop
        entry that merely has TryExec pointing at an AppImage is not ours."""
        paths = set()
        dangling = set()
        for _section_key, rec in Config.iter_app_records():
            desktop_path = rec.get('desktop_file_path', '')
            appimage_path = (rec.get('appimage_path', '')
                             or rec.get('file_path', ''))
            if not appimage_path:
                continue
            if desktop_path and os.path.exists(desktop_path):
                paths.add(os.path.realpath(appimage_path))
            elif desktop_path:
                dangling.add(desktop_path)
        if not os.path.isdir(self.user_desktop_files_path):
            return paths
        for file_name in os.listdir(self.user_desktop_files_path):
            desktop_path = os.path.join(self.user_desktop_files_path,
                                        file_name)
            # FreeDesktop spec: a desktop entry's file name ends in .desktop.
            if not file_name.endswith('.desktop'):
                continue
            # A stale record's desktop file is gone, so it cannot be this
            # one.
            if not os.path.isfile(desktop_path) or desktop_path in dangling:
                continue
            try:
                entry = DesktopEntry(path=desktop_path)
                parsed = launch.parse_entry_point_exec(entry.getExec())
            except Exception as e:
                logging.debug('is_installed: %s unreadable: %s',
                              desktop_path, e)
                continue
            if parsed is not None:
                image_path = parsed.get('image_path') or ''
                if image_path:
                    paths.add(os.path.realpath(image_path))
        return paths

    def is_installed(self, el: AppImageListElement) -> bool:
        """True when this element's bytes are an app the plugin integrates.

        A content match inside the managed folder is not enough: the folder
        also holds leftovers that were never (or no longer) integrated, and
        claiming "already integrated" for those made a removed app
        impossible to add back. Only a file a desktop entry backs can
        match.
        """
        if not el.file_path:
            return False

        integrated_real = self._integrated_appimage_paths()
        if not integrated_real:
            return False

        real_source = os.path.realpath(el.file_path)
        if real_source in integrated_real:
            return True

        default_folder = self._get_appimages_default_destination_path()
        if not os.path.exists(default_folder):
            return False
        for file_name in os.listdir(default_folder):
            installed_path = os.path.join(default_folder, file_name)
            try:
                real_candidate = os.path.realpath(installed_path)
            except OSError:
                continue
            # Never compare a file with itself: the source IS the candidate
            # when the user re-picked the managed copy.
            if real_candidate == real_source:
                continue
            if real_candidate not in integrated_real:
                continue
            if self.can_install_file(installed_path):
                try:
                    if filecmp.cmp(installed_path, el.file_path,
                                   shallow=False):
                        el.file_path = installed_path
                        return True
                except OSError as e:
                    logging.debug('compare failed: %s', e)

        return False

    def is_app_running(self, el: AppImageListElement, probe=None) -> bool:
        return is_app_running(el.file_path, probe=probe)

    # ---------------------------------------------------------- file checks

    def can_install_file(self, file_path: str) -> bool:
        """Replaces GearLever's shared-mime-info check with AppImage
        magic-byte detection (type 1 and type 2)."""
        try:
            return elf.get_appimage_type(file_path) in ('1', '2')
        except OSError:
            return False

    def get_appimage_type(self, el: AppImageListElement) -> str:
        return elf.get_appimage_type(el.file_path)

    def get_elf_arch(self, el: AppImageListElement) -> str:
        try:
            return elf.get_elf_arch(el.file_path)
        except (OSError, ValueError):
            return 'UNKNOWN'

    def create_list_element_from_file(self, file_path: str,
                                      return_new_el=False) -> AppImageListElement:
        if not self.can_install_file(file_path):
            raise InternalError('This file type is not supported')

        app_name = os.path.basename(file_path)
        file_size = os.stat(file_path).st_size

        el = AppImageListElement(
            name=os.path.splitext(app_name)[0],
            description='',
            version=None,
            provider=self.name,
            installed_status=InstalledStatus.NOT_INSTALLED,
            file_path=file_path,
            size=file_size,
            desktop_entry=None,
            trusted=True,
        )
        el.name = _strip_appimage_ext(app_name)
        try:
            el.architecture = self.get_elf_arch(el)
        except Exception:
            el.architecture = 'UNKNOWN'

        if return_new_el:
            return el

        if self.is_installed(el):
            for installed in self.list_installed():
                try:
                    if filecmp.cmp(installed.file_path, el.file_path,
                                   shallow=False):
                        return installed
                except OSError:
                    continue

        return el

    # ------------------------------------------------------------- install

    def refresh_data(self, el: AppImageListElement):
        extracted = self._load_appimage_metadata(el)
        if extracted.desktop_entry:
            el.name = extracted.desktop_entry.getName()
            el.version = extracted.desktop_entry.get('X-AppImage-Version')


def _strip_appimage_ext(name: str) -> str:
    import re
    return re.sub(r'\.appimage$', '', name, 1, re.IGNORECASE)
