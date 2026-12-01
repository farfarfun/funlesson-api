import os

from fastapi.testclient import TestClient

from funlesson_api import jobs as jobs_module
from funlesson_api import storage
from funlesson_api.main import app
from funlesson.models import (
    DiagramSpec,
    MediaInfo,
    Note,
    Outline,
    OutlineNode,
    Transcript,
)


def _fake_note(url: str) -> Note:
    return Note(
        media=MediaInfo(
            url=url,
            title="示例课程",
            duration=60.0,
            cover=None,
            audio_path="/tmp/audio.mp3",
        ),
        transcript=Transcript(full_text="这是转写文本", segments=[]),
        outline=Outline(
            title="示例课程",
            nodes=[OutlineNode(title="第一章", start=0.0, children=[])],
        ),
        mindmap="# 示例课程\n- 第一章（00:00）",
        diagrams=[DiagramSpec(title="流程图", mermaid="flowchart TD\n  A --> B")],
        ppt_path="/tmp/slides.pptx",
    )


def _client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "jobs.db"))
    return TestClient(app)


def test_create_and_fetch_course(tmp_path, monkeypatch):
    def fake_process(url, workdir, on_progress=None):
        if on_progress:
            on_progress("outline", None)
        return _fake_note(url)

    monkeypatch.setattr(jobs_module.pipeline, "process", fake_process)

    with _client(tmp_path, monkeypatch) as client:
        create_resp = client.post(
            "/api/courses", json={"url": "https://www.bilibili.com/video/BVexample"}
        )
        assert create_resp.status_code == 200
        body = create_resp.json()
        assert body["status"] == "pending"
        job_id = body["id"]

        detail = client.get(f"/api/courses/{job_id}").json()
        assert detail["status"] == "done"
        assert detail["result"]["outline"]["title"] == "示例课程"
        assert "audio_path" not in detail["result"]["media"]
        # 走完流程后停在最后一步汇报的 step，percent 没跟着传就还是 None
        assert detail["progress"] is None


def test_get_unknown_course_returns_404(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        resp = client.get("/api/courses/does-not-exist")
        assert resp.status_code == 404


def test_failed_pipeline_reports_error(tmp_path, monkeypatch):
    def fake_process(url, workdir, on_progress=None):
        raise RuntimeError("下载失败")

    monkeypatch.setattr(jobs_module.pipeline, "process", fake_process)

    with _client(tmp_path, monkeypatch) as client:
        job_id = client.post(
            "/api/courses", json={"url": "https://www.bilibili.com/video/BVbad"}
        ).json()["id"]
        detail = client.get(f"/api/courses/{job_id}").json()
        assert detail["status"] == "failed"
        assert detail["error"] == "下载失败"


def test_asr_progress_percent_is_exposed_and_reset_on_next_step(tmp_path, monkeypatch):
    """asr 阶段的百分比要能通过轮询接口看到，且切到下一步后应该被清空，
    不能把上一阶段的百分比错误地留在新阶段上。"""
    seen_progress_during_asr = {}

    def fake_process(url, workdir, on_progress=None):
        job_id = os.path.basename(workdir)
        on_progress("asr", 0.0)
        on_progress("asr", 0.42)
        seen_progress_during_asr["mid"] = storage.get_job(job_id)["progress"]
        on_progress("asr", 1.0)
        on_progress("outline", None)
        return _fake_note(url)

    monkeypatch.setattr(jobs_module.pipeline, "process", fake_process)

    with _client(tmp_path, monkeypatch) as client:
        job_id = client.post(
            "/api/courses", json={"url": "https://www.bilibili.com/video/BVexample"}
        ).json()["id"]

        detail = client.get(f"/api/courses/{job_id}").json()
        assert seen_progress_during_asr["mid"] == 0.42
        assert detail["status"] == "done"
        assert detail["progress"] is None  # outline 步骤把 progress 重置了


def test_rejects_unsupported_course_and_full_queue(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        response = client.post(
            "/api/courses", json={"url": "https://example.com/video"}
        )
        assert response.status_code == 422
        url = "https://www.bilibili.com/video/BVexample"
        for index in range(storage.MAX_ACTIVE_JOBS):
            assert storage.create_job(str(index), url)
        assert client.post("/api/courses", json={"url": url}).status_code == 429


def test_restart_marks_interrupted_jobs_failed(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch):
        url = "https://www.bilibili.com/video/BVexample"
        assert storage.create_job("pending", url)
        assert storage.create_job("running", url)
        storage.update_status("running", status="running", step="fetch")
        assert storage.create_job("complete", url)
        storage.update_status("complete", status="done")

    with _client(tmp_path, monkeypatch) as client:
        for job_id in ("pending", "running"):
            job = client.get(f"/api/courses/{job_id}").json()
            assert job["status"] == "failed"
            assert "重新提交" in job["error"]
        assert storage.get_job("complete")["status"] == "done"


def test_result_write_failure_marks_job_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(
        jobs_module.pipeline, "process", lambda url, *_args, **_kwargs: _fake_note(url)
    )

    def fail_save(*_args):
        raise OSError("write failed")

    monkeypatch.setattr(storage, "save_result", fail_save)
    with _client(tmp_path, monkeypatch) as client:
        result = client.post(
            "/api/courses", json={"url": "https://www.bilibili.com/video/BVexample"}
        )
        job = client.get(f"/api/courses/{result.json()['id']}").json()
        assert job["status"] == "failed"
        assert job["error"] == "write failed"
