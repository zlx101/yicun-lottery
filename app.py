# -*- coding: utf-8 -*-
"""
《一寸》读书抽奖系统 - 后端（Flask）
部署目标：Render Web Service（Free）

环境变量（在 Render 后台 Environment Variables 里配置，不要写死在代码里）：
  DEEPSEEK_API_KEY   必填，DeepSeek 开放平台 Key
  ADMIN_PASSWORD     必填，管理员抽奖/导出密码
  BOOK_COUNT         可选，默认 8
  DATA_FILE          可选，默认同目录 data.json

说明：
  - 提交提交时同步调用 DeepSeek 按百分制评分；
  - 评分异常时不占用提交次数，参与者可稍后重试；
  - 抽奖使用 secrets.SystemRandom()（操作系统密码学随机源），结果固化不可重抽；
  - Render 免费实例本地磁盘为临时存储：重新部署/实例重建后 data.json 可能丢失。
    请在抽奖后立即用 /admin 页面的"导出全部数据"备份一份 JSON。
"""

import os
import re
import json
import time
import secrets
import threading

from flask import Flask, request, jsonify, render_template_string
from flask_cors import CORS
import requests

from datetime import datetime, timezone, timedelta

CN_TZ = timezone(timedelta(hours=8))


def now_str():
    return datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")

app = Flask(__name__)

# 允许 dkfile.net 等静态前端跨域调用 /api/*
CORS(app, resources={r"/api/*": {"origins": "*"}})

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.getenv("DATA_FILE", os.path.join(BASE_DIR, "data.json"))
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "").strip()
DEEPSEEK_URL = os.getenv("DEEPSEEK_URL", "https://api.deepseek.com/chat/completions").strip()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "").strip()
try:
    BOOK_COUNT = int(os.getenv("BOOK_COUNT", "8") or "8")
except ValueError:
    BOOK_COUNT = 8

# ===== 50 位有效参会成员白名单（已排除成云杉、圣僧、4 位嘉宾）=====
PARTICIPANTS = [
    "焱", "星球卷姐", "破", "橙锋AI", "梦浮生", "Hgp", "wsy",
    "杨泷嵛", "冉", "小树懒", "8866", "照清", "姜诗玙", "谨言慎行",
    "刘懂AI", "上山", "阳光小才女", "小雅", "晴儿", "卢文华", "黄桃子",
    "猫不晚", "哈了个乐", "唐一", "雨浩", "渐入佳境", "种花家的赵相七", "谢某人",
    "Silence", "Mr. Yu", "阿成", "蔡伟杰", "渤海的风", "稚方Xttus", "M.F",
    "未知ai文明", "Moonfuns", "风悦江南", "杜扬", "不锈钢-赵兴鹏", "秋天", "静悄悄",
    "金手指", "九思", "Sunflower", "津东", "红花", "中关村一街的豆浆", "一然",
    "Xin", "元山", "静水流深", "阎坤@蓝色雨", "绝代梅vs罗",
    "测试01", "测试02", "测试03", "测试04", "测试05", "测试06", "测试07", "测试08", "测试09", "测试10",
]

EXCLUDED = ["成云杉", "圣僧", "学而 | 教育成长", "阿铭", "乔左心", "俊哥AI"]

_LOCK = threading.RLock()


def load_data():
    if not os.path.exists(DATA_FILE):
        return {"submissions": {}, "draw": None}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {"submissions": {}, "draw": None}
        data.setdefault("submissions", {})
        data.setdefault("draw", None)
        return data
    except Exception:
        return {"submissions": {}, "draw": None}


def save_data(data):
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DATA_FILE)


def normalize_text(s):
    return re.sub(r"[\s，。！？、；：,.!?;:\"'“”‘’（）()【】\[\]…—\-]", "", s or "")


def check_admin(pwd):
    if not ADMIN_PASSWORD:
        return False
    return secrets.compare_digest(str(pwd or ""), ADMIN_PASSWORD)


def deepseek_score(understanding):
    if not DEEPSEEK_API_KEY:
        return {"score": None, "comment": "服务端未配置 DEEPSEEK_API_KEY"}

    system_prompt = (
        "你是客观严谨的读书会评委，为飞巴《一寸》的30字理解活动按百分制评分。\n"
        "《一寸》核心思想：选择大于努力，算法优于盲目；开始始于‘寸’之功，每天进步一寸，"
        "每一寸的思考/实践/进步；一寸寸生欢喜，寸寸有相逢；"
        "对命运/风水的辩证与概率论证；对35岁危机的系统性破局。\n"
        "请严格按以下档位打分，不偏袒、不虚高、不凭昵称印象：\n"
        "- 0-59：跑题、敷衍、空洞套话、低于10字；\n"
        "- 60-74：切题但泛泛而谈，常见鸡汤/口号；\n"
        "- 75-84：有个人真实处境或具体视角，逻辑清晰；\n"
        "- 85-94：紧扣‘一寸’且有辩证/复利/算法/时间尺度等独特洞察，凝练有力；\n"
        "- 95-100：极少给，需极具原创哲思。\n"
        "评分维度：切题度30 + 思辨深度30 + 凝练表达20 + 真实独特性20。\n"
        "只输出 JSON：{\"score\": 整数0-100, \"comment\": \"一句客观简短点评，不超过40字\"}"
    )
    payload = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "参与者提交的30字理解：\n" + understanding},
        ],
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }
    try:
        r = requests.post(
            DEEPSEEK_URL,
            headers={
                "Authorization": "Bearer " + DEEPSEEK_API_KEY,
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=30,
        )
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"]
        obj = json.loads(content)
        score = max(0, min(100, int(round(float(obj.get("score", 0))))))
        return {"score": score, "comment": str(obj.get("comment", "")).strip()[:80]}
    except Exception as e:
        return {"score": None, "comment": "评分接口异常: " + str(e)[:80]}


# ============================== API ==============================

@app.route("/api/health")
def api_health():
    data = load_data()
    return jsonify({
        "ok": True,
        "submitted": len(data["submissions"]),
        "eligible": len([1 for r in data["submissions"].values() if r.get("score") is not None]),
        "has_api_key": bool(DEEPSEEK_API_KEY),
        "has_admin_password": bool(ADMIN_PASSWORD),
        "draw_done": bool(data.get("draw")),
        "book_count": BOOK_COUNT,
        "participant_count": len(PARTICIPANTS),
    })


@app.route("/api/participants")
def api_participants():
    return jsonify({"participants": PARTICIPANTS, "book_count": BOOK_COUNT})


@app.route("/api/list")
def api_list():
    data = load_data()
    items = []
    for name, rec in data["submissions"].items():
        items.append({
            "name": name,
            "text": rec.get("text", ""),
            "score": rec.get("score"),
            "comment": rec.get("comment", ""),
            "time": rec.get("time", ""),
        })
    items.sort(key=lambda x: (-(x["score"] if x["score"] is not None else -1), x["name"]))
    draw = data.get("draw")
    return jsonify({
        "items": items,
        "total": len(PARTICIPANTS),
        "submitted": len(items),
        "draw": draw,
    })


@app.route("/api/submit", methods=["POST"])
def api_submit():
    body = request.get_json(silent=True) or {}
    name = str(body.get("name") or "").strip()
    text = str(body.get("text") or "").strip()

    if name not in PARTICIPANTS:
        return jsonify({"error": "昵称不在有效参与名单中（已排除本人/组局官/嘉宾）"}), 400
    if len(text) < 10 or len(text) > 80:
        return jsonify({"error": "请控制在约30字（10-80字以内）"}), 400

    with _LOCK:
        data = load_data()
        if data.get("draw"):
            return jsonify({"error": "抽奖已结束，提交已关闭"}), 400
        if name in data["submissions"]:
            return jsonify({"error": "该昵称已提交过，每人限一次"}), 400

        norm = normalize_text(text)
        for rec in data["submissions"].values():
            if normalize_text(rec.get("text", "")) == norm:
                return jsonify({"error": "与已提交内容完全重复，请写下自己的真实理解"}), 400

        result = deepseek_score(text)
        if result.get("score") is None:
            # 评分失败不占用提交次数，允许稍后重试
            return jsonify({"error": "评分服务暂时不可用，请稍后重试（" + result.get("comment", "") + "）"}), 502

        data["submissions"][name] = {
            "text": text,
            "score": result["score"],
            "comment": result["comment"],
            "time": now_str(),
        }
        save_data(data)
        return jsonify({"ok": True, "score": result["score"], "comment": result["comment"]})


@app.route("/api/admin/draw", methods=["POST"])
def api_draw():
    body = request.get_json(silent=True) or {}
    if not check_admin(body.get("password")):
        return jsonify({"error": "管理员密码错误（或服务端未配置 ADMIN_PASSWORD）"}), 403

    with _LOCK:
        data = load_data()
        if data.get("draw"):
            return jsonify({"error": "已抽奖固化，不可重复抽", "draw": data["draw"]}), 400

        eligible = [n for n, r in data["submissions"].items() if r.get("score") is not None]
        if len(eligible) < BOOK_COUNT:
            return jsonify({"error": "有效评分人数不足 %d 人，当前 %d 人" % (BOOK_COUNT, len(eligible))}), 400

        rng = secrets.SystemRandom()
        eligible_sorted = sorted(eligible)
        winners = rng.sample(eligible_sorted, BOOK_COUNT)
        draw_record = {
            "time": now_str(),
            "random_source": "Python secrets.SystemRandom (OS CSPRNG)",
            "eligible_count": len(eligible),
            "book_count": BOOK_COUNT,
            "eligible_names": eligible_sorted,
            "winners": winners,
            "winner_details": [
                {
                    "name": w,
                    "score": data["submissions"][w]["score"],
                    "text": data["submissions"][w]["text"],
                    "comment": data["submissions"][w].get("comment", ""),
                }
                for w in winners
            ],
        }
        data["draw"] = draw_record
        save_data(data)
        return jsonify({"ok": True, "draw": draw_record})


@app.route("/api/draw_result")
def api_draw_result():
    return jsonify({"draw": load_data().get("draw")})


@app.route("/api/admin/export", methods=["POST"])
def api_export():
    body = request.get_json(silent=True) or {}
    if not check_admin(body.get("password")):
        return jsonify({"error": "管理员密码错误"}), 403
    data = load_data()
    data["_exported_at"] = now_str()
    return jsonify(data)


# ============================== 管理后台页面 ==============================

ADMIN_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>《一寸》抽奖管理后台</title>
<style>
  body{font-family:system-ui,"PingFang SC","Microsoft YaHei",sans-serif;background:#f4f1ea;margin:0;padding:24px;color:#2b2b2b}
  .card{max-width:860px;margin:0 auto;background:#fff;border-radius:16px;padding:24px;box-shadow:0 8px 24px rgba(0,0,0,.08)}
  h1{margin:0 0 6px;font-size:22px}
  .sub{color:#777;font-size:13px;margin-bottom:14px}
  label{display:block;font-weight:600;margin:12px 0 6px}
  input{width:100%;box-sizing:border-box;padding:10px;border:1px solid #d8d2c4;border-radius:8px;font-size:15px}
  button{padding:11px 16px;border:0;border-radius:8px;background:#1f6f5c;color:#fff;font-weight:600;cursor:pointer;margin:14px 8px 0 0;font-size:14px}
  button.gray{background:#6b6b6b}
  button:disabled{opacity:.5;cursor:not-allowed}
  pre{background:#f7f5ef;padding:14px;border-radius:10px;overflow:auto;font-size:13px;line-height:1.6;white-space:pre-wrap;word-break:break-all;margin-top:16px}
  .stat{background:#eef7f4;border-radius:10px;padding:12px 14px;font-size:14px;line-height:1.8;margin-top:14px}
  .winners{background:#fff7e6;border-radius:10px;padding:14px;margin-top:14px;font-size:14px;line-height:1.9}
  .winners b{color:#b45309}
</style>
</head>
<body>
<div class="card">
  <h1>《一寸》抽奖管理后台</h1>
  <div class="sub">抽奖使用操作系统密码学随机源，结果固化后不可重复抽取。</div>
  <label>管理员密码</label>
  <input id="pwd" type="password" placeholder="输入 ADMIN_PASSWORD">
  <div class="stat" id="stat">加载中...</div>
  <div>
    <button id="btnDraw" onclick="draw()">一键随机抽取 8 位中奖者</button>
    <button class="gray" onclick="loadStat()">刷新状态</button>
    <button class="gray" onclick="exportAll()">导出全部数据(JSON)</button>
  </div>
  <div id="winners" class="winners" style="display:none"></div>
  <pre id="out">等待操作...</pre>
</div>
<script>
async function loadStat(){
  try{
    const r = await fetch('/api/health');
    const d = await r.json();
    document.getElementById('stat').innerHTML =
      'API Key：' + (d.has_api_key ? '已配置' : '❌ 未配置') +
      '　|　管理员密码：' + (d.has_admin_password ? '已配置' : '❌ 未配置') + '<br>' +
      '参与名单：' + d.participant_count + ' 人　|　已提交：' + d.submitted +
      '　|　有效评分：' + d.eligible + '　|　抽奖状态：' + (d.draw_done ? '已抽奖固化' : '未抽奖');
    if(d.draw_done){ loadResult(); }
  }catch(e){
    document.getElementById('stat').textContent = '无法连接后端: ' + e.message;
  }
}
async function draw(){
  const password = document.getElementById('pwd').value;
  if(!password){ alert('请先输入管理员密码'); return; }
  if(!confirm('确认现在抽取 ' + 8 + ' 位中奖者？抽取后不可重复抽。')) return;
  const btn = document.getElementById('btnDraw');
  btn.disabled = true;
  try{
    const r = await fetch('/api/admin/draw',{
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({password})
    });
    const d = await r.json();
    if(!r.ok){ document.getElementById('out').textContent = JSON.stringify(d,null,2); return; }
    showWinners(d.draw);
    loadStat();
  }catch(e){
    document.getElementById('out').textContent = '请求失败: ' + e.message;
  }finally{ btn.disabled = false; }
}
async function loadResult(){
  const r = await fetch('/api/draw_result');
  const d = await r.json();
  if(d.draw) showWinners(d.draw);
}
function showWinners(draw){
  const box = document.getElementById('winners');
  box.style.display = 'block';
  let html = '<b>🎉 中奖名单（' + draw.time + ' 抽取，共 ' + draw.book_count + ' 位，有效候选 ' + draw.eligible_count + ' 位）</b><br>';
  (draw.winner_details || []).forEach(function(w, i){
    html += (i+1) + '. ' + esc(w.name) + '（' + w.score + ' 分）<br><span style="color:#555">' + esc(w.text) + '</span><br>';
  });
  html += '<span style="color:#888;font-size:12px">随机源：' + esc(draw.random_source) + '</span>';
  box.innerHTML = html;
}
async function exportAll(){
  const password = document.getElementById('pwd').value;
  if(!password){ alert('请先输入管理员密码'); return; }
  const r = await fetch('/api/admin/export',{
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({password})
  });
  const d = await r.json();
  if(!r.ok){ document.getElementById('out').textContent = JSON.stringify(d,null,2); return; }
  const blob = new Blob([JSON.stringify(d,null,2)], {type:'application/json'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'yicun-lottery-backup-' + new Date().toISOString().slice(0,19).replace(/[:T]/g,'-') + '.json';
  a.click();
  URL.revokeObjectURL(a.href);
  document.getElementById('out').textContent = '已导出备份文件。';
}
function esc(s){
  return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
  });
}
loadStat();
</script>
</body>
</html>"""


@app.route("/admin")
def admin():
    return render_template_string(ADMIN_HTML)


@app.route("/")
def index():
    return jsonify({
        "service": "yicun-lottery-api",
        "ok": True,
        "admin": "/admin",
        "health": "/api/health",
    })


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=False)
