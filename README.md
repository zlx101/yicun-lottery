# 《一寸》读书抽奖系统

飞巴《一寸》实体书 × 8 本 · 30 字「一寸」自我理解 · DeepSeek 百分制评分 · 密码学随机公平抽奖。

## 架构

```
dkfile.net 静态前端 (frontend/index.html)
        │  fetch /api/*
        ▼
Render Web Service (app.py, Flask)
        ├── DeepSeek API   评分（百分制，不偏袒、不虚高）
        └── data.json      提交与抽奖结果固化（临时存储）
```

## 目录

| 文件 | 说明 |
|---|---|
| `app.py` | 后端：50 人白名单、DeepSeek 评分、防重复提交、`secrets.SystemRandom` 抽 8 人、`/admin` 后台、导出备份 |
| `requirements.txt` | flask / flask-cors / requests / gunicorn |
| `render.yaml` | Render Blueprint 配置（可选） |
| `frontend/index.html` | 上传到 dkfile.net 的静态前端，顶部 `BACKEND_URL` 需替换为 Render 地址 |

## Render 部署

1. Render 控制台：**New + → Web Service**，连接本仓库。
2. 配置：
   - Region: `Singapore`，Runtime: `Python`，Instance Type: `Free`
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `gunicorn app:app --bind 0.0.0.0:$PORT`
3. 环境变量（Environment → Add Environment Variable）：
   - `DEEPSEEK_API_KEY`：DeepSeek 开放平台 Key（**只配在这里，不要写进代码或前端**）
   - `ADMIN_PASSWORD`：管理员密码（抽奖 / 导出用）
4. 部署到 `Live` 后验证：访问 `https://<服务名>.onrender.com/api/health`，应返回 `ok:true`、`has_api_key:true`、`participant_count:50`。

> 也支持 Blueprint：**New + → Blueprint** 选本仓库，Render 自动读取 `render.yaml`，只需填上面两个环境变量。

## 前端上线

1. 把 `frontend/index.html` 顶部的 `BACKEND_URL` 改成 Render 服务地址（末尾不带斜杠）。
2. 上传到 dkfile.net，得到公开链接发给群成员。

## 管理接口

| 接口 | 方法 | 说明 |
|---|---|---|
| `/api/health` | GET | 自检：Key / 管理员密码 / 提交数 / 抽奖状态 |
| `/api/participants` | GET | 50 人白名单 |
| `/api/list` | GET | 已提交榜单（含评分与抽奖结果） |
| `/api/submit` | POST | `{name, text}` 提交并评分 |
| `/admin` | GET | 网页管理后台：查看状态、一键抽 8 人、导出全部 JSON |
| `/api/admin/draw` | POST | `{password}` 抽奖并固化，不可重抽 |
| `/api/admin/export` | POST | `{password}` 导出全部数据备份 |
| `/api/draw_result` | GET | 查询已固化的抽奖结果 |

## 评分规则

百分制 = 切题度 30 + 思辨深度 30 + 凝练表达 20 + 真实独特性 20；`deepseek-chat`，temperature 0.1，JSON 输出，统一档位防止虚高：

- 0–59 跑题 / 敷衍 / 套话
- 60–74 切题但泛泛而谈
- 75–84 有个人真实处境或具体视角
- 85–94 紧扣「一寸」且有独特洞察
- 95–100 极少给

## 抽奖与公平性

- 每个昵称仅可提交 1 次，完全重复文本会被拦截；
- 候选池 = 已完成有效评分的提交者；
- `secrets.SystemRandom()`（操作系统密码学随机源）无放回抽 8 人；
- 结果写入 `data.json` 固化，重复抽取返回 400；
- 记录抽奖时间、随机源、候选人数、候选人名与中奖明细。

## 注意事项

- **Render 免费实例磁盘是临时的**：重新部署或实例重建后 `data.json` 可能丢失；抽奖后请在 `/admin` 点「导出全部数据(JSON)」备份。
- 免费实例 15 分钟无请求会休眠，首次访问唤醒需 30–60 秒（前端已做提示）；活动前可先访问 `/api/health` 预热。
- 若 Key 曾在聊天/公开渠道出现过，请在 DeepSeek 平台作废并重新生成。
