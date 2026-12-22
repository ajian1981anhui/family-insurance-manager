# 家庭保单管理系统

本地优先的家庭保单管理工具：上传 PDF 自动建档、全家保障总览、到期提醒与短险替换、邮件一键收保单。**数据就是你电脑上的一个文件夹，随时拷走。**

![Python](https://img.shields.io/badge/Python-3.11+-blue) ![License](https://img.shields.io/badge/license-MIT-green) ![SQLite](https://img.shields.io/badge/SQLite-local-3c7)

---

## 功能

| 模块 | 说明 |
|---|---|
| 保单档案 | 上传 PDF → AI 提取 13 项字段 → 人工核对入库；手动录入兜底 |
| 全家总览 | 按人 / 险种 / 公司三向查询；风险矩阵一目了然 |
| 到期提醒 | 7 / 30 天看板；短险续保替换链，历史永久保留 |
| 邮件导入 | 扫描邮箱标题 → 勾选 → 下载并解析（含 PDF 附件合同） |
| 凭证管理 | 规范命名、断链自愈、回收站；字段变更自动改名 |
| 安全 | 密码锁、防路径穿越、操作留痕；数据不上传任何云端 |

## 设计原则

1. **数据可搬** — SQLite + PDF 文件夹，换电脑 = 拷文件夹
2. **代码可搬** — 标准 Web 技术，零 npm、零平台绑定
3. **AI 可换** — 自填 API Key（如 DeepSeek），可随时关掉；手动录入永远可用
4. **人工确认** — AI 结果先进「待确认」，你核对后才入库

## 快速开始

### 方式一：源码运行

```bash
# 需要 Python 3.11+
pip install pypdf cryptography pillow   # PDF 识别用，可选
python app/main.py
# 浏览器自动打开 http://127.0.0.1:8520
```

或双击 `启动保单系统.bat`（Windows）。

### 方式二：EXE（Release 页下载）

解压后双击 `家庭保单管理系统.exe`，数据自动建在「文档」目录。

## 配置

- **数据目录**：改项目下 `数据目录.txt`（建议绝对路径，如 `%USERPROFILE%\Documents\家庭保单数据`）
- **AI 识别**：网页「设置 → AI 识别配置」里填 API Key；不填则仅手动录入
- **邮件收件**：「设置 → 邮件收件配置」填邮箱与授权码（QQ 等在邮箱设置里生成）

## 测试

```bash
python tests/test_01_smoke.py
python tests/test_02.py
# … test_03 ~ test_13，共 212 项断言
```

## 目录结构

```
app/           后端 + 前端（纯 Python 标准库 + 原生 JS）
tests/         一模块一套测试
docs/changes/  开发文档（需求/规格/计划三件套）
数据目录.txt   数据文件夹位置
```

## 说明

- 本工具只做**事实管理**（清单、到期、凭证），不提供保险建议
- 请自行备份数据文件夹；重要凭证请另存网盘/移动硬盘
- 仓库内不含任何真实保单数据；使用时数据保存在本机数据文件夹

## License

[MIT](LICENSE)
