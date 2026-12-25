import os
import sys
import tempfile
import unittest
from http import HTTPStatus
from types import SimpleNamespace
from unittest.mock import patch

import importlib

TARGET_DIR = os.environ.get("PYROBOX_TARGET", "dev_src")
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TMP_HOME = tempfile.TemporaryDirectory()
os.environ["HOME"] = _TMP_HOME.name
os.environ["USERPROFILE"] = _TMP_HOME.name

if TARGET_DIR == "src":
    sys.path.insert(0, ROOT_DIR)
    user_mgmt = importlib.import_module("src.user_mgmt")
    server = importlib.import_module("src.server")
else:
    sys.path.insert(0, os.path.join(ROOT_DIR, TARGET_DIR))
    import user_mgmt  # noqa: E402
    import server  # noqa: E402


def make_user(allowed_paths, permissions=None):
    if permissions is None:
        permissions = 1 << user_mgmt.UserPermission.DOWNLOAD.value
    u = user_mgmt.User({
        "uid": "u_test",
        "username": "tester",
        "permission": permissions,
        "allowed_paths": allowed_paths,
    })
    return u


class FakeRequest:
    def __init__(self, path="/"):
        self.path = path
        self.errors = []
        self.returned_files = []
        self.redirects = []

    def send_error(self, code, message="", cookie=None):
        self.errors.append((code, message))
        return ("error", code, message)

    def return_file(self, os_path, filename=None, cookie=None):
        self.returned_files.append((os_path, filename))
        return ("file", os_path)

    def redirect(self, url):
        self.redirects.append(url)
        return ("redirect", url)

    def guess_type(self, path):
        if path.endswith(".mp4"):
            return "video/mp4"
        return "application/octet-stream"


class TestUserIsPathAllowed(unittest.TestCase):
    def test_unrestricted_user_allows_all(self):
        u = make_user([])
        self.assertTrue(u.is_path_allowed("/public/a.txt"))
        self.assertTrue(u.is_path_allowed("/secret/creds.txt"))

    def test_restricted_user_allow_subtree(self):
        u = make_user([{"path": "/public", "type": "allow", "subdirs": True}])
        self.assertTrue(u.is_path_allowed("/"))
        self.assertTrue(u.is_path_allowed("/public"))
        self.assertTrue(u.is_path_allowed("/public/file.txt"))
        self.assertTrue(u.is_path_allowed("/public/sub/file.txt"))
        self.assertFalse(u.is_path_allowed("/secret"))
        self.assertFalse(u.is_path_allowed("/secret/creds.txt"))
        self.assertFalse(u.is_path_allowed("/public/../secret/creds.txt"))

    def test_restricted_user_no_subdirs(self):
        u = make_user([{"path": "/public", "type": "allow", "subdirs": False}])
        self.assertTrue(u.is_path_allowed("/public/file.txt"))
        self.assertFalse(u.is_path_allowed("/public/sub/file.txt"))


class TestHandlerPathACL(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pub_dir = os.path.join(self.tmp.name, "public")
        self.sec_dir = os.path.join(self.tmp.name, "secret")
        os.makedirs(self.pub_dir)
        os.makedirs(self.sec_dir)
        self.pub_file = os.path.join(self.pub_dir, "ok.txt")
        self.sec_file = os.path.join(self.sec_dir, "credentials.txt")
        self.sec_vid = os.path.join(self.sec_dir, "private.mp4")
        for p in (self.pub_file, self.sec_file, self.sec_vid):
            with open(p, "w", encoding="utf-8") as f:
                f.write("data")

        self.restricted = make_user([{"path": "/public", "type": "allow", "subdirs": True}])
        self.unrestricted = make_user([])

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_get_blocks_disallowed_file(self):
        req = FakeRequest("/secret/credentials.txt")
        with patch.object(server.Sconfig, "authorize_user", return_value=(self.restricted, None)):
            res = server.default_get(req, path=self.sec_file, url_path="/secret/credentials.txt")
        self.assertEqual(res, ("error", HTTPStatus.NOT_FOUND, "File not found"))
        self.assertEqual(req.returned_files, [])

    def test_default_get_allows_permitted_file(self):
        req = FakeRequest("/public/ok.txt")
        with patch.object(server.Sconfig, "authorize_user", return_value=(self.restricted, None)):
            res = server.default_get(req, path=self.pub_file, url_path="/public/ok.txt")
        self.assertEqual(res, ("file", self.pub_file))
        self.assertEqual(req.errors, [])

    def test_default_get_allows_unrestricted_user(self):
        req = FakeRequest("/secret/credentials.txt")
        with patch.object(server.Sconfig, "authorize_user", return_value=(self.unrestricted, None)):
            res = server.default_get(req, path=self.sec_file, url_path="/secret/credentials.txt")
        self.assertEqual(res, ("file", self.sec_file))

    def test_send_video_data_blocks_disallowed_file(self):
        req = FakeRequest("/secret/private.mp4?vid-data")
        with patch.object(server.Sconfig, "authorize_user", return_value=(self.restricted, None)):
            res = server.send_video_data(req, path=self.sec_vid, url_path="/secret/private.mp4")
        self.assertEqual(res, ("error", HTTPStatus.NOT_FOUND, "File not found"))

    def test_send_video_page_blocks_disallowed_file(self):
        req = FakeRequest("/secret/private.mp4?vid")
        with patch.object(server.Sconfig, "authorize_user", return_value=(self.restricted, None)):
            res = server.send_video_page(req, path=self.sec_vid, url_path="/secret/private.mp4")
        self.assertEqual(res, ("error", HTTPStatus.NOT_FOUND, "File not found"))


if __name__ == "__main__":
    unittest.main()
