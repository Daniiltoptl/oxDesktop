from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class LibraryPatchTests(unittest.TestCase):
    def test_pinned_library_patch_is_complete_and_idempotent(self):
        project = Path(__file__).resolve().parents[1]
        source = project / 'Telegram/lib_ui'
        files = [
            'ui/widgets/checkbox.h', 'ui/widgets/checkbox.cpp',
            'ui/widgets/buttons.cpp', 'ui/widgets/side_bar_button.h',
            'ui/widgets/side_bar_button.cpp',
            'ui/platform/win/ui_window_title_win.cpp',
        ]
        with tempfile.TemporaryDirectory(prefix='oxd-ui-patch-') as folder:
            root = Path(folder)
            library = root / 'Telegram/lib_ui'
            library.mkdir(parents=True)
            subprocess.run(['git', 'init', '--quiet', str(library)], check=True)
            for file in files:
                target = library / file
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(subprocess.check_output(['git', '-C', str(source), 'show', 'HEAD:' + file]))
            (root / 'tools/patches').mkdir(parents=True)
            for file in ('patch_lib_ui.py', 'patches/lib_ui_sidebar_icons.patch'):
                shutil.copyfile(project / 'tools' / file, root / 'tools' / file)
            command = [sys.executable, str(root / 'tools/patch_lib_ui.py')]
            first = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            snapshot = {file: (library / file).read_bytes() for file in files}
            self.assertIn(b'setIconPainter(', snapshot['ui/widgets/side_bar_button.h'])
            self.assertIn(b'MaterialDesign()', snapshot['ui/widgets/side_bar_button.cpp'])
            second = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertEqual(snapshot, {file: (library / file).read_bytes() for file in files})


if __name__ == '__main__':
    unittest.main()
