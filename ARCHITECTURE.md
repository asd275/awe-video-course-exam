# 视频组卷服务与数据流

网页及Chrome助手通过本机HTTP接口连接后台。仅保留视频组卷的服务入口和命令。

| 层 | 模块 | 契约 |
| --- | --- | --- |
| 启动 | `cli.py`、`__main__.py` | `web`启动服务；`course`提交、查询或恢复任务 |
| HTTP边界 | `app.py` | 同源、长度限制、上传校验、下载路径限制、助手独立认证 |
| 本地存储 | `config.py` | `AWE_HOME`及`.awe`；原子保存配置和B站登录资料 |
| 课程平台 | `course_video.py`、`course_login.py` | 只读课程元数据、字幕及用户扫码会话；不提供搜索签名或通用素材下载服务 |
| 素材整理 | `course_media.py`、`course_speech.py`、`course_material_context.py` | 分集、字幕/音频转写、画面OCR及教学证据位置 |
| 任务 | `course_jobs.py`、`course_workflow.py`、`course_core.py`、`course_resume.py` | 持久状态、暂停、范围/要求确认和可恢复阶段 |
| 教学核验 | `course_ai.py`、`course_precision*.py`、`course_paper_audit.py` | 原题的已教方法、完整官方路径、配额、题型、用时和整卷检查 |
| 题库连接 | `course_assistant.py`、`course_dom.py`、`course_chrome.py`、`assistant_extension/` | 普通Chrome授权、页面读取、验证码交接及断线恢复 |
| 官网交付 | `course_official.py`、`course_preview.py` | 题号、两版Word完整性和哈希核验；在线预览及打包 |
| 界面 | `web/`、`course_web.py` | 单一工作页、原生弹窗、任务搜索筛选及草稿保留 |

配置和任务数据保存在本机；打包只包含当前服务源码、网页资源、组卷助手及相关第三方许可。`course_render.py`用于已有本地文档兼容检查，正式交付始终以官网下载为准。

验收分为本地接口与浏览器回归，以及真实课程端到端验收。前者通过不代表后者已经通过。
