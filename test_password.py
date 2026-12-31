"""Password-protected zips. Needs pyzipper, the one optional module."""
import os
import sys
import unittest
import zipfile
from unittest import mock

import claude_session_port as csp
from test_import_safety import Base

try:
    import pyzipper  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False


@unittest.skipUnless(HAVE, 'pyzipper is not installed')
class Password(Base):
    def test_round_trip(self):
        csp.job.password = 'sésame 1'
        z = self.export(self.session())
        self.assertTrue(csp.zip_is_encrypted(z))
        with open(z, 'rb') as fh:
            self.assertNotIn(b'/w/p', fh.read())
        self.imp(z)
        self.assertEqual(self.tree(self.dest), ['projects/-new-q/s1.jsonl', 'projects/-new-q/s1/subagents/a.bin'])

    def test_wrong_or_missing_password(self):
        csp.job.password = 'right'
        z = self.export(self.session())
        for bad in ('wrong', None):
            csp.job.password = bad
            with self.assertRaises(csp.BadPassword):
                self.imp(z)
        self.assertEqual(os.listdir(self.dest), [])

    def test_every_zip_of_a_whole_export_is_protected(self):
        self.session()
        csp.job.password = 'pw'
        self.export_all()
        zips = [f for f in os.listdir(self.out) if f.endswith('.zip')]
        with_files = [f for f in zips if zipfile.ZipFile(os.path.join(self.out, f)).namelist()]
        self.assertIn('s1.zip', with_files)
        for f in with_files:
            self.assertTrue(csp.zip_is_encrypted(os.path.join(self.out, f)), f)
        self.assertEqual(self.export_all().count('[skip]'), 1)
        csp.job.password = None      # a protected bundle does not answer for a plain export
        self.assertNotIn('[skip]', self.export_all())


class WithoutTheModule(Base):
    def test_says_what_to_install(self):
        csp.job.password = 'pw'
        with mock.patch.dict(sys.modules, {'pyzipper': None}), self.assertRaises(csp.BadPassword) as cm:
            self.export(self.session())
        self.assertIn('pip install pyzipper', str(cm.exception.code))
        self.assertEqual(os.listdir(self.out), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
