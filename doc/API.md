# API 文档

所有接口前缀为 `/api/courses`。

## `POST /api/courses`

提交 B 站或抖音的 HTTPS 课程链接。服务同时接受最多 4 项待处理或运行中的任务，满后返回 429。

后台任务由单个服务进程执行，请使用单一 worker。重启会将待处理和运行中的任务标为失败，原链接可以重新提交。

此服务面向受信任的调用方。共享部署应由认证代理保护全部课程路由，并为下载进程限制私有网络访问、磁盘和执行时间。

请求体：

```json
{ "url": "https://www.bilibili.com/video/BVxxxxxxxx" }
```

响应：

```json
{ "id": "a1b2c3d4e5f6", "status": "pending" }
```

## `GET /api/courses/{id}`

查询任务状态与结果。`status` 取值：`pending` / `running` / `done` / `failed`；
`running` 时 `step` 依次为 `fetch` -> `asr` -> `outline` -> `mindmap` -> `ppt` -> `diagram`。

```json
{
  "id": "a1b2c3d4e5f6",
  "url": "...",
  "status": "done",
  "step": null,
  "error": null,
  "result": {
    "media": { "url": "...", "title": "...", "duration": 600.0, "cover": "..." },
    "transcript": { "full_text": "...", "segments": [{ "start": 0.0, "end": 3.2, "text": "..." }] },
    "outline": { "title": "...", "nodes": [{ "title": "...", "start": 0.0, "children": [] }] },
    "mindmap": "# 标题\n- 一级标题（00:00）",
    "diagrams": [{ "title": "...", "mermaid": "flowchart TD\n  A --> B" }]
  }
}
```

`status=failed` 时 `error` 字段是失败原因。

## `GET /api/courses/{id}/ppt`

下载生成的 `slides.pptx`，任务未完成时返回 409。

## `GET /api/courses/{id}/transcript`

单独获取转写结果（`{"transcript": {...}}`），任务未完成时返回 409。
