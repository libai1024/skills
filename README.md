# Skills

可分享的 AI 编程助手技能，首个技能用于整理嵌入式项目和毕业设计的交付资料。

| 技能 | 用途 |
| --- | --- |
| [embedded-project-delivery](skills/embedded-project-delivery/SKILL.md) | 设计交付目录、核对工程版本、准备学生使用说明、清理源码并封包校验 |

交付规范覆盖以下内容。

- 按开题、项目、答辩三个阶段整理 BSForge 学生资料，也支持客户指定的目录模板。
- 交付完整的 Keil 工程，说明从解压到打开 µVision 的步骤，并填入实际 `.uvprojx` 或 `.uvproj` 入口路径。
- Android APK 必须另提供可微信转发的安装包 ZIP，写清学生用安卓手机下载、保存、解压并点击 APK 安装的步骤。
- 从交付源码中排除 Markdown、AI 编程助手资料和版本库历史，递归检查嵌套源码 ZIP，保留工程依赖、运行资源和 TXT 许可证。
- 核对硬件工程、固件和 App 的版本，生成 SHA-256 清单，验证总 ZIP 与目录中的文件一致。

安装前准备 Node.js 22.20 或更新版本。在终端运行下面的命令，然后选择要安装到的 AI 编程助手。

```sh
npx skills add libai1024/skills --skill embedded-project-delivery -g
```

`-g` 表示安装到用户级目录，可在多个项目中使用。安装工具和参数见 [Skills CLI 文档](https://github.com/vercel-labs/skills/blob/main/docs/commands.md)。

也可以下载本仓库 ZIP，解压后把 `skills/embedded-project-delivery/` 整个目录复制到 AI 编程助手的技能目录。常见位置如下。

| 工具 | 用户级路径 |
| --- | --- |
| Codex | `~/.codex/skills/embedded-project-delivery/` |
| Claude Code | `~/.claude/skills/embedded-project-delivery/` |
| Cursor | `~/.cursor/skills/embedded-project-delivery/` |
| 支持共享目录的 Agent | `~/.agents/skills/embedded-project-delivery/` |

Windows 下将 `~` 换成用户目录 `%USERPROFILE%`。Zcode 等其他 AI IDE 使用各自配置的 skills 目录。安装后重新打开助手或新建会话，使其识别技能。

可以把下面这句话发给 AI 编程助手。将“本项目”换成实际项目目录，并补充本次交付的阶段和版本要求。

```text
使用 embedded-project-delivery，按开题、项目、答辩三个阶段整理本项目的交付副本。
写清每套 Keil 工程的打开步骤和实际入口路径。
APK 单独压成可微信转发的安装包 ZIP，并给学生写明手机下载安装步骤。
源码排除 Markdown 和 AI 编程资料，最后封包并校验 SHA-256。
```

技能内附 Python 检查工具，运行时使用标准库。查看命令和运行回归检查可用下面两条命令。

```sh
python3 skills/embedded-project-delivery/scripts/delivery.py --help
python3 -m unittest discover -s skills/embedded-project-delivery/scripts -p 'test_*.py'
```
