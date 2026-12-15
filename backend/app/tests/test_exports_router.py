import shutil
import tempfile
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config.setting import settings
from app.routers import files_router
from app.utils import export_utils

app = FastAPI()
app.include_router(files_router.router)
client = TestClient(app)


class TestExportsRoute(unittest.TestCase):
    def test_pending_plan_when_no_exports_file(self):
        work_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, work_dir, True)
        with (
            mock.patch.object(files_router, "get_work_dir", return_value=work_dir),
            mock.patch.object(settings, "EXPORT_FORMATS", "md,docx,tex"),
        ):
            response = client.get("/exports", params={"task_id": "t1"})

        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["status"], "pending")
        self.assertEqual(body["formats"], ["md", "docx", "tex"])
        urls = {item["format"]: item["url"] for item in body["artifacts"]}
        self.assertEqual(urls["tex"], "/static/t1/res.tex")

    def test_returns_saved_exports(self):
        work_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, work_dir, True)
        export_utils.save_exports(
            work_dir,
            {
                "task_id": "t1",
                "formats": ["tex"],
                "artifacts": [
                    {
                        "format": "tex",
                        "filename": "res.tex",
                        "url": "/static/t1/res.tex",
                        "status": "generated",
                    }
                ],
                "warnings": [],
                "tex": {
                    "filename": "res.tex",
                    "url": "/static/t1/res.tex",
                    "status": "generated",
                },
            },
        )
        with mock.patch.object(files_router, "get_work_dir", return_value=work_dir):
            response = client.get("/exports", params={"task_id": "t1"})

        body = response.json()
        self.assertEqual(body["formats"], ["tex"])
        self.assertEqual(body["tex"]["url"], "/static/t1/res.tex")


if __name__ == "__main__":
    unittest.main()
