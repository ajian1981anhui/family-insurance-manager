# 10 保单表格排序 — 计划

- 状态：**已完成**（2026-12-14 全绿 103/103）
- 日期：2026-12-14
- 依据：`intent.md`、`spec.md`

## 实现落点

| 文件 | 职责 |
|---|---|
| `app/db.py` | policies 加 sort_order 列（容错迁移） |
| `app/main.py` | POST /api/policies/reorder（一次性提交整表顺序） |
| `app/static/app.js` | setSort/setGroup/toggleManual/moveRow + 分组渲染 |
| `tests/test_10.py` | sort_order/reorder/编辑不打乱顺序 4 断言 |

## 检查记录

| 步骤 | 验收 | 结果 | 日期 |
|---|---|---|---|
| T0 测试先行 | — | 红（sort_order 缺失） | 2026-12-14 |
| T1 db 迁移 + reorder | A3 | 绿 4/4（含"编辑不打乱顺序"） | 2026-12-14 |
| T2 前端三层 | A1、A2、A4 | 通过（默认排序=到期紧急度） | 2026-12-14 |
| T3 回归整包 | A5 | 103/103 | 2026-12-14 |
