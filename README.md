<p align="center">
  <img src="docs/shots/video-course-banner.png" alt="awe 视频自动组卷：课程分析、原题核验与官网导出" width="100%">
</p>

<h1 align="center">awe · 视频自动组卷</h1>

<p align="center">从B站单集课程整理教学范围，按要求筛选学科网原题，通过官网导出学生卷与教师版。</p>

<p align="center">
  <a href="docs/视频自动组卷.md">安装与使用</a> ·
  <a href="docs/组卷助手安装.md">Chrome 助手</a> ·
  <a href="DESIGN.md">设计规范</a> ·
  <a href="docs/无人干预验收.md">验收进展</a>
</p>

## 使用流程

1. **提供课程**：粘贴B站单集链接，按需添加课件、讲义和选题要求。
2. **确认范围**：对照讲解转写与画面OCR，核对已教知识、方法和材料不确定项。
3. **设置试卷**：选择题型、题量、难度、考点配额，以及是否限制时长。
4. **核验原题**：根据本地整理的官方资料包，将教学目标映射到真实知识点、解题方法目录，读取候选并核对原题、官方解析和教学适配。
5. **官网下载**：预览、下载学生卷及含官方答案与解析的教师版，查看题目来源和核验记录。

任务列表在独立弹窗中支持搜索、筛选和窗口内滚动；任务可暂停并保留进度，切换时保留表单草稿。

确认要求时可启用有限自动补题与故障恢复；题量、教学范围和质量检查保持原要求。模型设置支持1至4路并发核验，默认2路，所有模型请求共享上限并统一处理限流。读取原题可与核验重叠，官网导航、整卷复核和导出由主流程统一调度。实际并发对照及局限见[核验并发对照](docs/核验并发对照.md)。

<img src="docs/shots/video-course.png" alt="视频自动组卷网页" width="100%">

## 本地运行

推荐 Python 3.10–3.12，安装普通Chrome及ffmpeg，并将ffmpeg加入系统PATH。

```powershell
git clone https://github.com/asd275/awe-video-course-exam.git
cd awe-video-course-exam
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[course]"
.venv\Scripts\python.exe -m awe.cli web --port 8770
```

打开 <http://127.0.0.1:8770/>。在页面配置模型，通过[组卷助手](docs/组卷助手安装.md)连接已登录组卷网的普通Chrome；B站登录按需扫码。

需要NVIDIA GPU转写时，参照[转写安装说明](docs/视频自动组卷.md)安装 `course-gpu` 组件和本地语音模型。

### 数据位置

- 默认数据目录：用户目录下的 `.awe`；可用环境变量 `AWE_HOME` 指定。
- 模型配置、登录信息、上传资料、任务和生成文件保存在本机。
- 当前安装中显式配置的 `AWE_HOME`、课程缓存和任务格式保持可用。
- 只在本机监听；API写入校验同源，助手传输使用独立连接凭据。

## 命令行

```powershell
awe web --port 8770
awe course "课程链接" --count 15 --difficulty 适中 --requirements "选题要求"
awe course --status 任务编号
awe course --resume 任务编号
```

网页提供完整的范围确认、资料管理、任务控制和试卷预览功能。

## 实现与依赖

2.0 版本专用于视频组卷。服务入口、配置存储、课程平台读取及扫码会话为当前项目的独立实现；设计和模块关系见 [ARCHITECTURE.md](ARCHITECTURE.md)。

课程整理使用讲解转写、画面OCR和本地素材缓存；模型判断教学范围和原题适配。题库操作由普通Chrome中的组卷助手完成，最终Word文件由学科网官网生成。

Python依赖由包管理器安装，界面使用的Lucide图标及其许可证单独保留，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 检查

安装课程依赖和Chrome后运行：

```powershell
python -m unittest discover -s tests -p "test_*.py"
python -m pip wheel --no-deps --wheel-dir dist .
```

测试使用隔离目录、本地浏览器页面和模型替身，检查HTTP边界、素材读取、教学核验、任务恢复、官网下载校验和界面操作。

## 当前边界

- 讲解转写和画面OCR不能代表已理解纯图形；小公式识别仍可能不足。
- 原题须核对官方解析和已教证据；信息不足、未教方法或课外内容应明确报告。
- 遇到官网验证仍需手动完成，会员权益以官网实际返回为准。
- 原15题无人干预流程尚未通过完整验收，不能以离线回归代替；记录见[无人干预验收](docs/无人干预验收.md)。

## 文档

| 内容 | 文档 |
| --- | --- |
| 安装、模型与转写设置 | [视频自动组卷](docs/视频自动组卷.md) |
| 扩展安装与连接 | [组卷助手安装](docs/组卷助手安装.md) |
| 官方选题依据 | [官方选题依据](docs/组卷网官方选题依据.md) |
| 本地官方资料包与真实目录映射 | [官方资料包](docs/官方资料包.md)、[官方节点映射](docs/官方节点映射.md) |
| 检索、分页和访问控制 | [题库检索与访问控制](docs/题库检索与访问控制.md) |
| 并发调度与真实接口对照 | [并行核验](docs/并行核验与浏览器调度.md)、[核验并发对照](docs/核验并发对照.md) |
| 界面规范 | [DESIGN.md](DESIGN.md) |
| 服务与模块关系 | [ARCHITECTURE.md](ARCHITECTURE.md) |

## 许可证

[MIT](LICENSE)，Copyright © 2026 asd275。
