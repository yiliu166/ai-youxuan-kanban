# -*- coding: utf-8 -*-
"""锦策 AI 优选：抓取各品种 5 个模型的历史命中率 / 置信度 / 方向。

辉辉信号正文只写在锦策Pro那一行。计划任务 08:25 / 20:15 启动，
信号没更新就每 10 分钟重试，写出 CSV 或到 09:00 / 21:00 开盘就退出。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
LOG_DIR = HERE / "logs"
PROFILE_DIR = HERE / "chrome_profile"
CONFIG_PATH = HERE / "config.json"
RADAR_URL = "https://bbs.zhqh.com.cn/bbs/#/cai3"

BOARDS = ("黑色系", "农产品", "化工系", "有色系")
SKIP_CARD_NAMES = {
    "查看详情", "已订阅", "黑色系", "农产品", "化工系", "有色系",
    "晨间瞻势", "晨间趋势", "暮夜研判", "信号雷达", "订阅管理", "订阅", "已发布",
    "辉辉", "小G", "混元", "关注", "不构成投资建议",
    "☆", "★", "✓", "×",
    "粳米",
}
KNOWN_VARIETIES = {
    "焦煤", "焦炭", "螺纹钢", "热轧卷板", "热卷", "铁矿石", "硅铁", "锰硅",
    "铜", "铝", "锌", "铅", "镍", "锡", "不锈钢", "氧化铝", "白银", "黄金",
    "原油", "燃油", "燃料油", "LPG", "沥青", "石油沥青", "甲醇", "20号胶", "PTA", "PVC", "LLDPE",
    "苯乙烯", "聚丙烯", "塑料", "玻璃", "纯碱", "尿素", "纸浆", "短纤",
    "豆粕", "豆油", "棕榈油", "菜籽粕", "菜籽油", "大豆", "玉米", "淀粉",
    "棉花", "白糖", "苹果", "红枣", "鸡蛋", "生猪", "花生",
    "碳酸锂", "工业硅", "多晶硅", "烧碱", "原木",
    "黄大豆", "鲜鸡蛋", "精对苯二甲酸", "聚氯乙烯", "线型低密度聚乙烯",
    "豆一", "豆二",
}
# 卡片上显示名 -> CSV 标准名
DISPLAY_TO_NAME = {
    "PTA": "精对苯二甲酸",
    "PVC": "聚氯乙烯",
    "LLDPE": "线型低密度聚乙烯",
    "塑料": "线型低密度聚乙烯",
    "豆一": "黄大豆",
    "豆二": "黄大豆",
    "黄大豆1号": "黄大豆",
    "黄大豆2号": "黄大豆",
    "沥青": "石油沥青",
    "热卷": "热轧卷板",
    "鸡蛋": "鲜鸡蛋",
    "聚氯乙烯（PVC）": "聚氯乙烯",
    "聚氯乙烯(PVC)": "聚氯乙烯",
    "精对苯二甲酸（PTA）": "精对苯二甲酸",
    "精对苯二甲酸(PTA)": "精对苯二甲酸",
    "线型低密度聚乙烯（LLDPE）": "线型低密度聚乙烯",
    "线型低密度聚乙烯(LLDPE)": "线型低密度聚乙烯",
    "PG": "LPG",
    "pg": "LPG",
}
# 标准名 -> 卡片上可能出现的点击名
CLICK_ALIASES: dict[str, list[str]] = {
    "精对苯二甲酸": ["PTA", "精对苯二甲酸（PTA）", "精对苯二甲酸(PTA)"],
    "聚氯乙烯": ["PVC", "聚氯乙烯（PVC）", "聚氯乙烯(PVC)"],
    "线型低密度聚乙烯": ["LLDPE", "塑料", "线型低密度聚乙烯（LLDPE）", "线型低密度聚乙烯(LLDPE)"],
    "黄大豆": ["豆一", "豆二", "黄大豆1号", "黄大豆2号"],
    "鲜鸡蛋": ["鸡蛋"],
    "石油沥青": ["沥青"],
    "热轧卷板": ["热卷"],
    "LPG": ["PG", "pg"],
}
JUNK_NAME = re.compile(
    r"夜盘|早盘|辉辉|关注|不构|投资|建议|预计|叠加|冲突|提涨|利多|利空|"
    r"震荡|冲高|回落|突破|压制|关税|预期|外盘|高开|补涨|走弱|增仓|"
    r"跌破|收涨|收于|落地|消息|主导|升级|美伊|第五|模型观点"
)
SESSION_LABEL = {"morning": "晨间瞻势", "night": "暮夜研判"}
# 详情页右侧现在是 5 张卡片：DeepSeek、GLM、锦策Pro、Hunyuan-Turbo、Kimi
MODEL_COUNT = 5
RETRY_SECONDS = 10 * 60
# 晨间重试到 09:00 日盘开盘，暮夜重试到 21:00 夜盘开盘
MARKET_OPEN = {"morning": (9, 0), "night": (21, 0)}
DIR_MAP = {
    "偏多": 1,
    "看多": 1,
    "做多": 1,
    "多": 1,
    "偏空": -1,
    "看空": -1,
    "做空": -1,
    "空": -1,
}
CSV_HEADER = [
    "抓取时间",
    "会话",
    "板块",
    "名称",
    "模型",
    "历史命中率",
    "置信度",
    "方向",
    "摘要",
    "辉辉信号",
]

JS_LIST_CARDS = r"""
() => {
  const known = ['线型低密度聚乙烯','精对苯二甲酸','石油沥青','热轧卷板','不锈钢','氧化铝','菜籽粕','菜籽油','棕榈油','黄大豆','鲜鸡蛋','聚氯乙烯','聚丙烯','苯乙烯','螺纹钢','铁矿石','碳酸锂','工业硅','多晶硅','焦煤','焦炭','硅铁','锰硅','甲醇','20号胶','沥青','燃料油','燃油','LPG','原油','白银','黄金','棉花','白糖','苹果','红枣','鸡蛋','生猪','花生','豆粕','豆油','大豆','玉米','淀粉','纯碱','尿素','纸浆','短纤','玻璃','塑料','烧碱','原木','铜','铝','锌','铅','镍','锡','豆一','豆二','LLDPE','PTA','PVC','PG','黄大豆1号','黄大豆2号'];
  const codeMap = {PTA:'精对苯二甲酸',PVC:'聚氯乙烯',LLDPE:'线型低密度聚乙烯',塑料:'线型低密度聚乙烯',豆一:'黄大豆',豆二:'黄大豆',沥青:'石油沥青',热卷:'热轧卷板',鸡蛋:'鲜鸡蛋',黄大豆1号:'黄大豆',黄大豆2号:'黄大豆',PG:'LPG',LPG:'LPG','聚氯乙烯（PVC）':'聚氯乙烯','聚氯乙烯(PVC)':'聚氯乙烯','精对苯二甲酸（PTA）':'精对苯二甲酸','精对苯二甲酸(PTA)':'精对苯二甲酸','线型低密度聚乙烯（LLDPE）':'线型低密度聚乙烯','线型低密度聚乙烯(LLDPE)':'线型低密度聚乙烯'};
  const skipWord = /订阅|信号|已发布|最高置信|模型|看多|看空|详情|查看|逻辑|命中|偏多|偏空|提醒|实际|方向|置信|DeepSeek|Mimo|Qwen|Hunyuan|MiniMax|GLM|Kimi|GPT|Claude|Mini|辉辉|小G|混元|关注|不构|投资|建议/;
  const junkClick = /^[☆★✓×\s]+$/;
  const sortedKnown = known.slice().sort((a, b) => b.length - a.length);
  const firstLine = (t) => ((t || '').split('\n')[0] || '').replace(/\s+/g, '');
  const isCard = (t) => {
    if (!t || t.length < 50) return false;
    if (!t.includes('最高置信')) return false;
    return t.includes('模型方向') || t.includes('信号已发布') || t.includes('查看详情');
  };
  const cleanPrefix = (compact) => {
    if (compact.startsWith('小') && compact.length > 2) {
      const rest = compact.slice(1);
      for (const n of sortedKnown) {
        if (rest.startsWith(n)) return rest;
      }
    }
    return compact;
  };
  const parseLine = (rawLine) => {
    let compact = cleanPrefix((rawLine || '').replace(/\s+/g, ''));
    if (!compact || junkClick.test(compact) || skipWord.test(compact)) return null;
    for (const n of sortedKnown) {
      if (compact.startsWith(n)) {
        const clickName = rawLine.split(/[\d%+]/)[0].trim().replace(/\s+/g, '') || n;
        return { name: codeMap[n] || n, clickName: clickName || n };
      }
    }
    const codeM = compact.match(/^(PTA|PVC|LLDPE|LPG|PX|EB|EG|PF|SH|PG)/);
    if (codeM) {
      const c = codeM[1];
      return { name: codeMap[c] || c, clickName: c };
    }
    const m = compact.match(/^(\d+号[\u4e00-\u9fff]{1,8}|[\u4e00-\u9fff]{2,12}(?:[（(][^)）]+[)）])?(?:\d号)?)/);
    if (!m || skipWord.test(m[1]) || junkClick.test(m[1])) return null;
    const clickName = m[1];
    let name = codeMap[clickName] || clickName.replace(/[（(].*[)）]/, '').replace(/\d号$/, '');
    if (/黄大豆|豆一|豆二/.test(clickName)) name = '黄大豆';
    if (name.startsWith('小') && name.length > 2) {
      const rest = name.slice(1);
      if (sortedKnown.includes(rest)) name = rest;
    }
    return { name, clickName };
  };
  const parseTitle = (cardText) => {
    const lines = (cardText || '').split('\n').map((s) => s.trim()).filter(Boolean);
    for (const rawLine of lines.slice(0, 5)) {
      const hit = parseLine(rawLine);
      if (hit) return hit;
    }
    return { name: '', clickName: '' };
  };
  const collectRoots = (root, out) => {
    if (!root || !root.querySelectorAll) return;
    out.push(root);
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) collectRoots(el.shadowRoot, out);
    }
  };
  const roots = [];
  collectRoots(document, roots);
  const cardEls = [];
  for (const root of roots) {
    for (const el of root.querySelectorAll('div,article,section,li')) {
      const t = el.innerText || '';
      if (!isCard(t)) continue;
      cardEls.push(el);
    }
  }
  const leaves = cardEls.filter((el) => !cardEls.some((o) => o !== el && el.contains(o)));
  const seen = new Set();
  const cards = [];
  const addCard = (el) => {
    const t = el.innerText || '';
    const { name, clickName } = parseTitle(t);
    if (!name || !clickName || junkClick.test(clickName) || skipWord.test(clickName)) return;
    if (name.startsWith('小') && name.length > 2) return;
    if (seen.has(name)) return;
    seen.add(name);
    cards.push({ name, clickName, text: t.replace(/\s+/g, ' ').slice(0, 200) });
  };
  for (const el of leaves) addCard(el);
  if (cards.length < 2) {
    for (const root of roots) {
      for (const el of root.querySelectorAll('*')) {
        const t = (el.textContent || '').replace(/\s+/g, '');
        if (t !== '查看详情' && t !== '查看详情▼' && !t.startsWith('查看详情')) continue;
        let p = el.parentElement;
        for (let i = 0; i < 12 && p; i++) {
          if (isCard(p.innerText || '')) { addCard(p); break; }
          p = p.parentElement;
        }
      }
    }
  }
  return cards;
}
"""

JS_FIND_CARD = r"""
(want) => {
  const labels = Array.isArray(want) ? want : [want];
  const wants = labels.map((s) => (s || '').replace(/\s+/g, '')).filter(Boolean);
  if (!wants.length) return null;
  // 只认卡片标题开头的品种名。不能用 includes：「橡胶」会命中「丁二烯橡胶」，
  // 「丙烯」会命中「聚丙烯」，「燃料油」会命中「低硫燃料油」。
  const titleHit = (text, w) => {
    if (!text || !w) return false;
    const lines = String(text).split('\n').map((s) => s.replace(/\s+/g, '')).filter(Boolean);
    for (const raw of lines) {
      let line = raw.replace(/^[☆★✓×]+/, '').split(/最高置信|模型方向|查看详情|信号已发布/)[0];
      if (!line || /^[+\-.\d%]+$/.test(line)) continue;
      if (line.startsWith('小') && !String(w).startsWith('小')) line = line.slice(1);
      return line === w || line.startsWith(w);
    }
    return false;
  };
  const isCard = (t) => {
    if (!t || t.length < 50) return false;
    if (!t.includes('最高置信')) return false;
    return t.includes('模型方向') || t.includes('信号已发布') || t.includes('查看详情');
  };
  const nodes = [...document.querySelectorAll('div,article,section,li')];
  const cards = nodes.filter((el) => {
    const t = el.innerText || '';
    if (!isCard(t)) return false;
    return wants.some((w) => titleHit(t, w));
  });
  const leaf = cards.filter((el) => !cards.some((o) => o !== el && el.contains(o)));
  leaf.sort((a, b) => (a.innerText || '').length - (b.innerText || '').length);
  return leaf[0] || null;
}
"""

JS_SCROLL_TO_CARD = r"""
(clickName) => {
  const labels = Array.isArray(clickName) ? clickName : [clickName];
  const wants = labels.map((s) => (s || '').replace(/\s+/g, '')).filter(Boolean);
  // 只认卡片标题开头的品种名。不能用 includes：「橡胶」会命中「丁二烯橡胶」，
  // 「丙烯」会命中「聚丙烯」，「燃料油」会命中「低硫燃料油」。
  const titleHit = (text, w) => {
    if (!text || !w) return false;
    const lines = String(text).split('\n').map((s) => s.replace(/\s+/g, '')).filter(Boolean);
    for (const raw of lines) {
      let line = raw.replace(/^[☆★✓×]+/, '').split(/最高置信|模型方向|查看详情|信号已发布/)[0];
      if (!line || /^[+\-.\d%]+$/.test(line)) continue;
      if (line.startsWith('小') && !String(w).startsWith('小')) line = line.slice(1);
      return line === w || line.startsWith(w);
    }
    return false;
  };
  const isCard = (t) => {
    if (!t || t.length < 50) return false;
    if (!t.includes('最高置信')) return false;
    return t.includes('模型方向') || t.includes('信号已发布') || t.includes('查看详情');
  };
  const nodes = [...document.querySelectorAll('div,article,section,li')];
  const cards = nodes.filter((el) => {
    const t = el.innerText || '';
    if (!isCard(t)) return false;
    return wants.some((w) => titleHit(t, w));
  });
  const card = cards.filter((el) => !cards.some((o) => o !== el && el.contains(o)))
    .sort((a, b) => (a.innerText || '').length - (b.innerText || '').length)[0];
  if (!card) return false;
  card.scrollIntoView({ block: 'center', inline: 'nearest' });
  return true;
}
"""

JS_CLICK_VARIETY = r"""
(clickName) => {
  const labels = Array.isArray(clickName) ? clickName : [clickName];
  const wants = labels.map((s) => (s || '').replace(/\s+/g, '')).filter(Boolean);
  if (!wants.some((w) => w && !w.includes("'") && !w.includes('"') && !/^[☆★✓×]+$/.test(w))) return false;
  // 只认卡片标题开头的品种名。不能用 includes：「橡胶」会命中「丁二烯橡胶」，
  // 「丙烯」会命中「聚丙烯」，「燃料油」会命中「低硫燃料油」。
  const titleHit = (text, w) => {
    if (!text || !w) return false;
    const lines = String(text).split('\n').map((s) => s.replace(/\s+/g, '')).filter(Boolean);
    for (const raw of lines) {
      let line = raw.replace(/^[☆★✓×]+/, '').split(/最高置信|模型方向|查看详情|信号已发布/)[0];
      if (!line || /^[+\-.\d%]+$/.test(line)) continue;
      if (line.startsWith('小') && !String(w).startsWith('小')) line = line.slice(1);
      return line === w || line.startsWith(w);
    }
    return false;
  };
  const isCard = (t) => {
    if (!t || t.length < 50) return false;
    if (!t.includes('最高置信')) return false;
    return t.includes('模型方向') || t.includes('信号已发布') || t.includes('查看详情');
  };
  const nodes = [...document.querySelectorAll('div,article,section,li')];
  const cards = nodes.filter((el) => {
    const t = el.innerText || '';
    if (!isCard(t)) return false;
    return wants.some((w) => titleHit(t, w));
  });
  const sorted = cards.filter((el) => !cards.some((o) => o !== el && el.contains(o)));
  sorted.sort((a, b) => (a.innerText || '').length - (b.innerText || '').length);
  const card = sorted[0];
  if (!card) return false;
  card.scrollIntoView({ block: 'center', inline: 'nearest' });
  const cr = card.getBoundingClientRect();
  const pts = [
    [cr.left + 40, cr.top + 18],
    [cr.left + 60, cr.top + 26],
    [cr.left + 28, cr.top + 34],
    [cr.left + 80, cr.top + 20],
  ];
  const fireClick = (el) => {
    if (!el) return false;
    try { el.click(); return true; } catch (e) {}
    try {
      el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window }));
      return true;
    } catch (e) {}
    return false;
  };
  for (const [x, y] of pts) {
    const hit = document.elementFromPoint(x, y);
    if (!hit || !card.contains(hit)) continue;
    const ht = (hit.innerText || hit.textContent || '').replace(/\s+/g, '');
    if (/查看逻辑|收起逻辑|查看详情|查看研报|已订阅|信号已发布|订阅/.test(ht)) continue;
    if (fireClick(hit)) return true;
  }
  for (const w of wants) {
    const titles = [...card.querySelectorAll('h1,h2,h3,h4,strong,b,a,span,div,p')].filter((el) => {
      const t = (el.innerText || '').replace(/\s+/g, '');
      if (!t || /^[☆★✓×]+$/.test(t)) return false;
      if (!titleHit(el.innerText || '', w)) return false;
      const r = el.getBoundingClientRect();
      return r.width >= 6 && r.height >= 6 && r.width <= 320 && r.height <= 56 && (r.top - cr.top) <= 80;
    });
    const leaves = titles.filter((el) => !titles.some((o) => o !== el && el.contains(o)));
    leaves.sort((a, b) => {
      const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
      return (ra.top - rb.top) || (ra.left - rb.left) || (ra.width * ra.height - rb.width * rb.height);
    });
    const el = leaves[0];
    if (!el) continue;
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left + 10, r.top + r.height / 2);
    if (hit && /查看逻辑|收起逻辑|查看详情|查看研报/.test((hit.innerText || '').replace(/\s+/g, ''))) continue;
    if (fireClick(hit && el.contains(hit) ? hit : el)) return true;
  }
  return false;
}
"""

JS_CLICK_DETAIL = r"""
(clickName) => {
  const labels = Array.isArray(clickName) ? clickName : [clickName];
  const wants = labels.map((s) => (s || '').replace(/\s+/g, '')).filter(Boolean);
  // 只认卡片标题开头的品种名。不能用 includes：「橡胶」会命中「丁二烯橡胶」，
  // 「丙烯」会命中「聚丙烯」，「燃料油」会命中「低硫燃料油」。
  const titleHit = (text, w) => {
    if (!text || !w) return false;
    const lines = String(text).split('\n').map((s) => s.replace(/\s+/g, '')).filter(Boolean);
    for (const raw of lines) {
      let line = raw.replace(/^[☆★✓×]+/, '').split(/最高置信|模型方向|查看详情|信号已发布/)[0];
      if (!line || /^[+\-.\d%]+$/.test(line)) continue;
      if (line.startsWith('小') && !String(w).startsWith('小')) line = line.slice(1);
      return line === w || line.startsWith(w);
    }
    return false;
  };
  const isCard = (t) => {
    if (!t || t.length < 50) return false;
    if (!t.includes('最高置信')) return false;
    return t.includes('模型方向') || t.includes('信号已发布') || t.includes('查看详情');
  };
  const nodes = [...document.querySelectorAll('div,article,section,li')];
  const cards = nodes.filter((el) => {
    const t = el.innerText || '';
    if (!isCard(t)) return false;
    return wants.some((w) => titleHit(t, w));
  });
  const card = cards.filter((el) => !cards.some((o) => o !== el && el.contains(o)))
    .sort((a, b) => (a.innerText || '').length - (b.innerText || '').length)[0];
  if (!card) return false;
  card.scrollIntoView({ block: 'center', inline: 'nearest' });
  const btns = [...card.querySelectorAll('a,button,span,div,p')].filter((el) => {
    const t = (el.textContent || '').replace(/\s+/g, '');
    return t === '查看详情' || t.startsWith('查看详情') || t === '查看研报' || t.startsWith('查看研报');
  });
  const leaves = btns.filter((el) => !btns.some((o) => o !== el && el.contains(o)));
  leaves.sort((a, b) => {
    const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
    return (rb.top - ra.top) || (rb.left - ra.left);
  });
  const btn = leaves[0];
  if (!btn) return false;
  btn.click();
  return true;
}
"""

JS_COLLAPSE_LOGIC = r"""
() => {
  const nodes = [...document.querySelectorAll('a,button,span,div,p')];
  let n = 0;
  for (const pass of [0, 1]) {
    for (const el of nodes) {
      const t = (el.innerText || '').replace(/\s+/g, '');
      if (t !== '收起逻辑' && t !== '查看逻辑') continue;
      if (t.length > 8) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 8 || r.height < 8 || r.width > 180) continue;
      el.click();
      n += 1;
    }
  }
  return n;
}
"""

JS_CLOSE_POPUP = r"""
() => {
  const body = (document.body && document.body.innerText) || '';
  if (!body.includes('模型观点')) return false;
  const title = [...document.querySelectorAll('div,span,h1,h2,h3,p')].find((el) => (el.textContent || '').trim() === '模型观点');
  if (title) {
    let box = title.parentElement;
    for (let i = 0; i < 6 && box; i++) {
      const btn = [...box.querySelectorAll('button,span,i,div')].find((el) => {
        const t = (el.textContent || '').replace(/\s+/g, '');
        const a = (el.getAttribute('aria-label') || '') + (el.className || '');
        const r = el.getBoundingClientRect();
        return t === '×' || t === 'X' || /close|关闭/i.test(a) || (t === '' && r.width <= 36 && r.height <= 36 && r.top < (title.getBoundingClientRect().top + 40));
      });
      if (btn) { btn.click(); return true; }
      box = box.parentElement;
    }
  }
  return false;
}
"""

JS_DEBUG_CARDS = r"""
() => {
  const t = (document.body && document.body.innerText) || '';
  const collect = (root, out) => {
    if (!root || !root.querySelectorAll) return;
    for (const el of root.querySelectorAll('*')) {
      out.push(el);
      if (el.shadowRoot) collect(el.shadowRoot, out);
    }
  };
  const els = [];
  try { collect(document, els); } catch (e) {}
  const confNodes = els.filter((el) => {
    const s = el.innerText || '';
    return s.includes('最高置信') && s.length > 40 && s.length < 2500;
  }).length;
  return {
    url: location.href,
    len: t.length,
    alumina: t.includes('氧化铝'),
    conf: t.includes('最高置信'),
    detail: t.includes('查看详情'),
    detail2: t.includes('详情'),
    dir: t.includes('模型方向'),
    long: t.includes('看多'),
    confNodes,
    head: t.replace(/\s+/g, ' ').slice(0, 180),
  };
}
"""

JS_EXTRACT_MODELS = r"""
() => {
  const hitCount = (t) => ((t || '').match(/历史命中率/g) || []).length;
  const findCard = (start) => {
    let el = start;
    for (let k = 0; k < 12 && el; k++) {
      const cls = (el.className || '').toString();
      if (el.tagName === 'ARTICLE' && cls.includes('cai2-ljcard')) return el;
      el = el.parentElement;
    }
    el = start;
    let card = start;
    for (let k = 0; k < 12 && el; k++) {
      const t = el.innerText || '';
      const hc = hitCount(t);
      if (hc === 1 && t.includes('置信度') && /偏多|偏空|看多|看空/.test(t)) card = el;
      if (hc > 1) break;
      el = el.parentElement;
    }
    return card;
  };
  const pickModel = (raw) => {
    let model = (raw.split('历史命中率')[0] || '').trim();
    const m = model.match(/(DeepSeek(?:-V[\d.]+|[\d.\-]*)|GLM(?:-[\d.]+)?|锦策Pro|Hunyuan-Turbo|Kimi(?:-[\d.]+)?)/);
    if (m) return m[1];
    model = model.replace(/.*\s/, '').trim();
    return model;
  };
  const pickSummary = (card, dirWord) => {
    if (!card) return '';
    const flat = (card.innerText || '').replace(/\s+/g, ' ').trim();
    const esc = dirWord.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const m = flat.match(new RegExp(esc + '\\s*[▼▲↑↓]*\\s*(.+)$'));
    if (m && m[1]) {
      const s = m[1].trim();
      if (s.length >= 4 && /[\u4e00-\u9fff]/.test(s) && !/历史命中率|置信度/.test(s)) return s;
    }
    const lines = (card.innerText || '').split('\n').map((s) => s.trim()).filter(Boolean);
    for (const line of lines) {
      const lm = line.match(/(?:偏多|偏空|看多|看空)\s*[▼▲↑↓]*\s*(.+)$/);
      if (lm && lm[1].length >= 4 && /[\u4e00-\u9fff]/.test(lm[1]) && !/历史命中率|置信度/.test(lm[1])) {
        return lm[1].replace(/\s+/g, ' ').trim();
      }
    }
    return '';
  };
  const cards = [...document.querySelectorAll('article.cai2-ljcard')];
  const rows = [];
  const seen = new Set();
  const sources = cards.length ? cards : (() => {
    const snap = document.evaluate(
      "//*[contains(text(),'历史命中率')]",
      document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null
    );
    const out = [];
    for (let i = 0; i < snap.snapshotLength; i++) {
      const card = findCard(snap.snapshotItem(i));
      if (card && !out.includes(card)) out.push(card);
    }
    return out;
  })();
  for (const card of sources) {
    const raw = (card.innerText || '').replace(/\s+/g, ' ').trim();
    if (!raw.includes('历史命中率') || !raw.includes('置信度') || !/偏多|偏空|看多|看空/.test(raw)) continue;
    const hit = raw.match(/历史命中率\s*(\d+)\s*%/);
    const conf = raw.match(/置信度\s*(\d+)\s*%/);
    const dir = raw.match(/偏多|偏空|看多|看空/);
    const model = pickModel(raw);
    if (!model || !hit || !conf || !dir || seen.has(model)) continue;
    seen.add(model);
    rows.push({
      model,
      hit: parseInt(hit[1], 10),
      conf: parseInt(conf[1], 10),
      dir: dir[0],
      summary: pickSummary(card, dir[0]),
    });
  }
  return rows;
}
"""

JS_CLICK_ENTER_YOUXUAN = r"""
() => {
  const norm = (s) => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const all = [...document.querySelectorAll('button,a,div,span,p')];
  const cands = all.filter((el) => {
    const t = norm(el.innerText);
    return /进入\s*AI优选/.test(t) && t.length <= 16;
  });
  const leaves = cands.filter((el) => !cands.some((o) => o !== el && el.contains(o)));
  const el = leaves.find((e) => {
    const r = e.getBoundingClientRect();
    const st = window.getComputedStyle(e);
    return r.width > 8 && r.height > 8 && st.visibility !== 'hidden' && st.display !== 'none';
  }) || leaves[0];
  if (!el) return false;
  el.click();
  return true;
}
"""

JS_CLICK_YOUXUAN_TAB = r"""
() => {
  const norm = (s) => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const nodes = [...document.querySelectorAll('a,button,div,span,li')];
  const tabs = nodes.filter((el) => norm(el.innerText) === 'AI优选' || norm(el.textContent) === 'AI优选');
  const leaves = tabs.filter((el) => !tabs.some((o) => o !== el && el.contains(o)));
  const nearOverview = leaves.find((el) => {
    let p = el.parentElement;
    for (let i = 0; i < 6 && p; i++) {
      const t = p.innerText || '';
      if (t.includes('概览') && t.includes('模型PK')) return true;
      p = p.parentElement;
    }
    return false;
  });
  const el = nearOverview || leaves[0];
  if (!el) return false;
  el.click();
  return true;
}
"""

JS_CLICK_BOARD = r"""
(board) => {
  if ((location.href || '').includes('cai3-detail')) return false;
  const want = (board || '').replace(/\s+/g, '');
  const boards = ['黑色系','农产品','化工系','有色系'];
  const tabLabels = ['已订阅', ...boards];
  const normText = (s) => (s || '')
    .replace(/\u00a0/g, '')
    .replace(/[\s\u200b\u200c\u200d\ufeff]/g, '')
    .replace(/[０-９]/g, (ch) => String.fromCharCode(ch.charCodeAt(0) - 0xFEE0));
  const norm = (el) => normText(el.innerText || el.textContent || '');
  const core = (t) => t.replace(/^[^\u4e00-\u9fff]+/, '');
  const isBoardLabel = (t) => {
    if (t === want) return true;
    if (!t.startsWith(want)) return false;
    const rest = t.slice(want.length);
    return rest.length <= 8 && /^[^\u4e00-\u9fffA-Za-z]*\d*[^\u4e00-\u9fffA-Za-z]*$/.test(rest);
  };
  const parentOf = (el) => {
    if (!el) return null;
    if (el.parentElement) return el.parentElement;
    const root = el.getRootNode && el.getRootNode();
    return (root && root.host) || null;
  };
  // 已订阅且只剩 1 张卡片时，板块条和卡片在同一区域。
  // 只有祖先里板块标签少于 3 个，才算进了单张卡片，避免把「黑色系 7」这种筛选条滤掉。
  const insideOneCard = (el) => {
    let p = parentOf(el);
    for (let i = 0; i < 14 && p; i++) {
      const t = p.innerText || '';
      const n = (t.match(/最高置信/g) || []).length;
      const tabHits = tabLabels.filter((bd) => t.includes(bd)).length;
      if (n === 1 && tabHits < 3 && t.length > 40 && t.length < 2600) return true;
      p = parentOf(p);
    }
    return false;
  };
  const inTabStrip = (el) => {
    let p = parentOf(el);
    for (let i = 0; i < 6 && p; i++) {
      const raw = p.innerText || '';
      const hits = boards.filter((bd) => raw.includes(bd)).length;
      if (hits >= 3 && raw.length < 160 && !raw.includes('最高置信')) return true;
      p = parentOf(p);
    }
    return false;
  };
  const all = [];
  const collect = (root) => {
    if (!root || !root.querySelectorAll) return;
    for (const el of root.querySelectorAll('*')) {
      all.push(el);
      if (el.shadowRoot) collect(el.shadowRoot);
    }
  };
  collect(document);
  const cands = all.filter((el) => {
    const t = core(norm(el));
    return isBoardLabel(t) && t.length <= 18 && !insideOneCard(el);
  });
  if (!cands.length) return false;
  const leaves = cands.filter((el) => !cands.some((o) => o !== el && el.contains(o)));
  leaves.sort((a, b) => {
    const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
    const strip = (el) => (inTabStrip(el) ? 1 : 0);
    const sib = (el) => {
      const p = el.parentElement;
      if (!p) return 0;
      return boards.filter((bd) => [...p.children].some((c) => core(norm(c)).startsWith(bd))).length;
    };
    return (strip(b) - strip(a)) || (sib(b) - sib(a)) || (ra.top - rb.top) || (norm(a).length - norm(b).length);
  });
  const el = leaves[0];
  if (!el) return false;
  try { el.scrollIntoView({ block: 'nearest', inline: 'nearest' }); } catch (e) {}
  el.click();
  return true;
}
"""

JS_BOARD_PROBE = r"""
() => {
  const keys = ['已订阅','黑色系','农产品','化工系','有色系'];
  const out = [];
  const seen = new Set();
  const walk = (root) => {
    if (!root || !root.querySelectorAll) return;
    for (const el of root.querySelectorAll('*')) {
      const t = (el.innerText || el.textContent || '').replace(/\s+/g, '');
      if (t && t.length <= 18 && keys.some((k) => t.includes(k)) && !seen.has(t)) {
        seen.add(t);
        out.push(t);
      }
      if (el.shadowRoot) walk(el.shadowRoot);
    }
  };
  walk(document);
  return out.slice(0, 24).join(' | ') || '(页面上没有板块文字)';
}
"""

JS_BACK_TO_LIST = r"""
() => {
  const titles = [...document.querySelectorAll('a,button,span,div')].filter((el) => {
    const t = (el.textContent || '').replace(/\s+/g, '');
    return (t === '锦策·AI优选' || (t.includes('锦策') && t.includes('AI优选'))) && t.length <= 14;
  });
  const title = titles.filter((el) => !titles.some((o) => o !== el && el.contains(o)))[0];
  if (!title) return false;
  const tr = title.getBoundingClientRect();
  let bar = title.parentElement;
  for (let i = 0; i < 6 && bar; i++) {
    const back = [...bar.querySelectorAll('button,a,div,span')].find((el) => {
      if (el === title || el.contains(title)) return false;
      const r = el.getBoundingClientRect();
      if (r.width < 10 || r.height < 10 || r.width > 56 || r.height > 56) return false;
      if (r.right > tr.left + 6) return false;
      if (Math.abs((r.top + r.height / 2) - (tr.top + tr.height / 2)) > 22) return false;
      return true;
    });
    if (back) { back.click(); return true; }
    bar = bar.parentElement;
  }
  try { title.click(); return true; } catch (e) {}
  return false;
}
"""

JS_CLICK_SCOPE_TAB = r"""
(label) => {
  const want = (label || '').replace(/\s+/g, '');
  const morning = want.includes('晨间');
  const tabs = [...document.querySelectorAll('button,div,span,a')].filter((b) => {
    const t = (b.innerText || '').replace(/\s+/g, '');
    if (!t || t.length > 8) return false;
    if (t === want || t.includes(want)) return true;
    if (morning && t.includes('晨间')) return true;
    if (want.includes('暮夜') && t.includes('暮夜')) return true;
    return false;
  });
  const leaves = tabs.filter((el) => !tabs.some((o) => o !== el && el.contains(o)));
  const inRadar = leaves.find((b) => {
    let p = b.parentElement;
    for (let i = 0; i < 14 && p; i++) {
      const txt = p.innerText || '';
      if (txt.includes('信号雷达') && (txt.includes('晨间') || txt.includes('暮夜'))) return true;
      p = p.parentElement;
    }
    return false;
  });
  const el = inRadar || leaves.find((b) => (b.className || '').includes('scope-tab')) || leaves[0];
  if (!el) return { ok: false, reason: 'not found' };
  const pressed = el.getAttribute('aria-pressed') === 'true';
  const cls = el.className || '';
  const selected = pressed || /active|selected|current|is-on|pressed/i.test(cls);
  if (selected) return { ok: true, skipped: true, cls, pressed };
  el.click();
  return { ok: true, skipped: false, cls, pressed };
}
"""

JS_SIDEBAR_TEXT = r"""
() => {
  const aside = document.querySelector('aside.cai2-det-rail, aside.cai2-rail');
  if (aside && (aside.innerText || '').includes('历史命中率')) return aside.innerText || '';
  const labels = ['各模型逻辑判断', '各模型详细判断'];
  for (const lab of labels) {
    const el = [...document.querySelectorAll('*')].find((n) => (n.textContent || '').trim() === lab);
    if (!el) continue;
    let p = el.parentElement;
    for (let i = 0; i < 8 && p; i++) {
      const t = p.innerText || '';
      if ((t.match(/历史命中率/g) || []).length >= 2) return t;
      p = p.parentElement;
    }
  }
  return document.body.innerText || '';
}
"""

JS_READ_SIGNAL_TIME = r"""
(label) => {
  const want = (label || '').replace(/\s+/g, '');
  const other = want.includes('晨间') ? '暮夜' : (want.includes('暮夜') ? '晨间' : '');
  const all = [];
  const collect = (root) => {
    if (!root || !root.querySelectorAll) return;
    for (const el of root.querySelectorAll('*')) {
      all.push(el);
      if (el.shadowRoot) collect(el.shadowRoot);
    }
  };
  collect(document);
  let best = '';
  let bestLen = 1e9;
  const consider = (t) => {
    if (!t || !t.includes('信号时间') || t.length >= bestLen || t.length > 1400) return;
    if (want && !t.includes(want)) return;
    if (other && t.includes(other)) return;
    const times = [...t.matchAll(/信号时间\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2}\s+\d{1,2}[:：]\d{2})/g)];
    if (times.length !== 1) return;
    best = times[0][1];
    bestLen = t.length;
  };
  const leaves = all.filter((el) => {
    const t = (el.innerText || el.textContent || '').replace(/\s+/g, '');
    return !!want && t.length <= want.length + 6 && t.includes(want);
  });
  for (const leaf of leaves) {
    let node = leaf;
    for (let i = 0; i < 8 && node; i++) {
      consider(node.innerText || '');
      if (best && bestLen < 800) break;
      node = node.parentElement;
    }
    if (best) break;
  }
  if (!best) {
    for (const el of all) consider(el.innerText || '');
  }
  return best;
}
"""

JS_EXTRACT_HUIHUI = r"""
() => {
  const compact = (s) => (s || '').replace(/\s+/g, '');
  const all = [];
  const collect = (root) => {
    if (!root || !root.querySelectorAll) return;
    for (const el of root.querySelectorAll('*')) {
      all.push(el);
      if (el.shadowRoot) collect(el.shadowRoot);
    }
  };
  collect(document);
  const isModelSide = (t) => (
    t.includes('各模型逻辑判断')
    || t.includes('各模型详细判断')
    || ((t.match(/历史命中率/g) || []).length >= 2)
  );
  const looksLikeBody = (t) => {
    if (!t || isModelSide(t)) return false;
    if (t.includes('执行摘要') || t.includes('全景复盘') || t.includes('基本面深度')) return true;
    if (t.includes('信号时间') && t.includes('最新价')) return false;
    return t.length > 180;
  };
  const clickExpand = (root) => {
    if (!root || !root.querySelectorAll) return false;
    let clicked = false;
    for (const el of root.querySelectorAll('button,a,span,div')) {
      const t = compact(el.innerText || el.textContent || '');
      if (t !== '展开' && t !== '展开全文' && t !== '查看全部' && t !== '查看更多') continue;
      const r = el.getBoundingClientRect();
      if (r.width < 8 || r.height < 8 || r.width > 180) continue;
      try { el.click(); clicked = true; } catch (e) {}
    }
    return clicked;
  };
  const labels = all.filter((el) => compact(el.innerText || el.textContent || '') === '辉辉信号');
  labels.sort((a, b) => (a.getBoundingClientRect().height || 99) - (b.getBoundingClientRect().height || 99));
  let text = '';
  let clicked = false;
  const label = labels[0];
  if (label) {
    let node = label;
    for (let i = 0; i < 10 && node && node.parentElement; i++) {
      const parent = node.parentElement;
      const t = parent.innerText || '';
      if (isModelSide(t)) break;
      if (!looksLikeBody(t) && !t.includes('执行摘要') && !t.includes('基本面')) {
        node = parent;
        continue;
      }
      const kids = [...parent.children].filter((k) => looksLikeBody(k.innerText || ''));
      let target = parent;
      if (kids.length) {
        kids.sort((a, b) => (b.innerText || '').length - (a.innerText || '').length);
        const longLen = (kids[0].innerText || '').length;
        if (longLen >= Math.max(80, t.length * 0.72)) target = kids[0];
      }
      clicked = clickExpand(target) || clicked;
      text = (target.innerText || '').trim();
      break;
    }
  }
  if (!text || text.length < 40) {
    const body = (document.body && document.body.innerText) || '';
    const start = body.indexOf('辉辉信号');
    if (start >= 0) {
      let rest = body.slice(start);
      let end = rest.length;
      for (const mark of ['各模型逻辑判断', '各模型详细判断']) {
        const i = rest.indexOf(mark);
        if (i > 20 && i < end) end = i;
      }
      const sliced = rest.slice(0, end).trim();
      if (sliced.length > text.length) text = sliced;
    }
  }
  return { text, clicked };
}
"""

_log_fp = None


def log(msg: str) -> None:
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    if _log_fp:
        _log_fp.write(line + "\n")
        _log_fp.flush()


def load_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"use_cdp": True}
    with path.open("r", encoding="utf-8-sig") as f:
        cfg = json.load(f)
    if "use_cdp" not in cfg:
        cfg["use_cdp"] = True
    return cfg


def _spawn_chrome(cmd: list[str], log_file: Path | None = None) -> subprocess.Popen[Any]:
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fp = log_file.open("w", encoding="utf-8", errors="replace")
        proc = subprocess.Popen(cmd, stdout=fp, stderr=subprocess.STDOUT, **kwargs)
        proc._jince_log_fp = fp  # type: ignore[attr-defined]
        return proc
    try:
        return subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs
        )
    except (FileNotFoundError, OSError):
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)


def _read_tail(path: Path, n: int = 40) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return ""
    return "\n".join(lines[-n:]).strip()


def default_output_dir() -> Path:
    """「文档\\AI优选原始数据」；文档目录按当前用户取，换电脑、换用户名都适用。"""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
            return Path(buf.value) / "AI优选原始数据"
    except Exception:
        pass
    return Path.home() / "Documents" / "AI优选原始数据"


def resolve_session(raw: str) -> str:
    s = (raw or "auto").strip().lower()
    if s in ("morning", "am", "晨间", "晨间趋势", "晨间瞻势"):
        return "morning"
    if s in ("night", "evening", "pm", "暮夜", "暮夜研判"):
        return "night"
    hour = datetime.now().hour
    return "morning" if hour < 14 else "night"


def market_open_dt(session_key: str, now: datetime | None = None) -> datetime:
    now = now or datetime.now()
    hour, minute = MARKET_OPEN[session_key]
    return now.replace(hour=hour, minute=minute, second=0, microsecond=0)


def reached_market_open(session_key: str, now: datetime | None = None) -> bool:
    now = now or datetime.now()
    return now >= market_open_dt(session_key, now)


def market_open_label(session_key: str) -> str:
    hour, minute = MARKET_OPEN[session_key]
    kind = "日盘" if session_key == "morning" else "夜盘"
    return f"{hour:02d}:{minute:02d}{kind}"


_SIGNAL_CLOCK_RE = re.compile(
    r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})\s+(\d{1,2})[:：](\d{2})"
)


def parse_signal_clock(text: str) -> datetime | None:
    m = _SIGNAL_CLOCK_RE.search(text or "")
    if not m:
        return None
    try:
        return datetime(
            int(m.group(1)), int(m.group(2)), int(m.group(3)),
            int(m.group(4)), int(m.group(5)),
        )
    except ValueError:
        return None


def signal_is_fresh(session_key: str, signal_dt: datetime, now: datetime | None = None) -> bool:
    """晨间要是当天 12 点前的信号，暮夜要是当天 12 点后的信号。"""
    now = now or datetime.now()
    if signal_dt.date() != now.date():
        return False
    if session_key == "morning":
        return signal_dt.hour < 12
    return signal_dt.hour >= 12


def _canonical_name(name: str, click_name: str = "") -> str:
    n = (name or "").strip()
    c = (click_name or "").strip()
    for raw in (n, c):
        if raw in DISPLAY_TO_NAME:
            return DISPLAY_TO_NAME[raw]
    for raw in (n, c):
        if raw.startswith("小") and len(raw) > 2:
            rest = raw[1:]
            if rest in DISPLAY_TO_NAME:
                return DISPLAY_TO_NAME[rest]
            if rest in KNOWN_VARIETIES:
                return rest
    if n in KNOWN_VARIETIES:
        return n
    if c in KNOWN_VARIETIES:
        return c
    return n or c


def _title_starts_with(text: str, label: str) -> bool:
    """标题必须从品种名开头对齐，避免「橡胶」点到「丁二烯橡胶」。"""
    line = re.sub(r"\s+", "", text or "")
    line = re.sub(r"^[☆★✓×]+", "", line)
    label = (label or "").strip()
    if not line or not label:
        return False
    if line.startswith("小") and not label.startswith("小"):
        line = line[1:]
    return line == label or line.startswith(label)


def _click_labels(name: str, click_name: str = "") -> list[str]:
    canon = _canonical_name(name, click_name)
    labels: list[str] = []
    for item in (click_name, name, canon):
        item = (item or "").strip()
        if item and item not in labels:
            labels.append(item)
    for item in CLICK_ALIASES.get(canon, []):
        if item not in labels:
            labels.append(item)
    return labels


def _valid_variety_name(name: str) -> bool:
    name = _canonical_name(name)
    if not name or name in SKIP_CARD_NAMES:
        return False
    if re.fullmatch(r"[☆★✓×]+", name):
        return False
    if name.startswith("小") and name[1:] in KNOWN_VARIETIES:
        return False
    if name in KNOWN_VARIETIES:
        return True
    if JUNK_NAME.search(name):
        return False
    if name[0].isdigit():
        return False
    if re.fullmatch(r"[A-Za-z]{2,6}", name):
        return name.upper() in {"PTA", "PVC", "LLDPE", "LPG", "PG", "PX", "EB", "EG", "PF", "SH"}
    return bool(re.fullmatch(r"[\u4e00-\u9fff]{1,10}", name))


def unique_csv_path(folder: Path, label: str, day: str) -> Path:
    base = folder / f"{label}{day}.csv"
    if not base.exists():
        return base
    n = 2
    while True:
        p = folder / f"{label}{day}_{n}.csv"
        if not p.exists():
            return p
        n += 1


def map_direction(text: str) -> int | None:
    t = (text or "").strip()
    if t in DIR_MAP:
        return DIR_MAP[t]
    for k, v in DIR_MAP.items():
        if k in t:
            return v
    return None


def _clean_summary(text: str) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    s = re.sub(r"查看详情|查看逻辑|收起逻辑|模型观点|各模型逻辑判断|各模型详细判断", "", s)
    return s.strip()


def _is_jince_pro(model: str) -> bool:
    return "锦策Pro" in (model or "").replace(" ", "")


def _is_huihui_chrome(line: str) -> bool:
    """方向、置信度、分享、免责声明和单独的图标，都不是分析正文。"""
    compact = re.sub(r"\s+", "", line or "")
    if not compact:
        return False
    if "模型研报仅供参考" in compact or "不构成投资建议" in compact:
        return True
    if "辉辉信号" in compact or "模型判断依据" in compact:
        return True
    rest = re.sub(r"置信度[:：]?\d+(?:\.\d+)?%?", "", compact)
    rest = re.sub(r"[看偏做][多空涨跌][▼▲↑↓▾▴▽△]*", "", rest)
    rest = rest.replace("分享", "")
    rest = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", rest)
    return rest == ""


def _clean_huihui(text: str) -> str:
    """只留辉辉信号下面的分析正文，去掉开头的方向/置信度/分享和结尾免责声明。"""
    raw = (text or "").replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
    for mark in ("各模型逻辑判断", "各模型详细判断"):
        cut = raw.find(mark)
        if cut > 0:
            raw = raw[:cut]
    lines = [ln.strip() for ln in raw.split("\n")]
    if any("信号时间" in ln and "最新价" in "\n".join(lines) for ln in lines) and any(
        ln.startswith("执行摘要") or ln == "执行摘要" for ln in lines
    ):
        idx = next(i for i, ln in enumerate(lines) if ln == "执行摘要" or ln.startswith("执行摘要"))
        title = ""
        j = idx - 1
        while j >= 0 and not lines[j]:
            j -= 1
        if j >= 0 and not _is_huihui_chrome(lines[j]):
            prev = lines[j]
            if "信号时间" not in prev and "最新价" not in prev:
                title = prev
        lines = ([title] if title else []) + lines[idx:]
    while lines and (not lines[0] or _is_huihui_chrome(lines[0])):
        lines.pop(0)
    while lines and (not lines[-1] or _is_huihui_chrome(lines[-1])):
        lines.pop()
    body = "\n".join(lines).strip()
    return re.sub(r"\n{3,}", "\n\n", body)


def parse_sidebar_summaries(text: str) -> dict[str, str]:
    """从侧栏全文解析各模型摘要（方向标签后的中文段落）。"""
    out: dict[str, str] = {}
    if not text:
        return out
    next_model = r"(?:DeepSeek|GLM|辉辉|锦策|Hunyuan|Kimi|Mimo|Mini|Qwen|Xiaomi|历史命中率|各模型|$)"
    pattern = re.compile(
        r"([^\n]{1,50}?)\s*历史命中率\s*(\d+)\s*%\s*置信度\s*(\d+)\s*%\s*(偏多|偏空|看多|看空)\s*[▼▲↑↓]*\s*"
        r"(.+?)"
        rf"(?=\s*{next_model})",
        re.S,
    )
    for m in pattern.finditer(text.replace("\r", "")):
        model = re.sub(r"\s+", " ", m.group(1).strip()).split("\n")[-1].strip()
        model = re.sub(r".*(各模型逻辑判断|各模型详细判断)", "", model).strip()
        model = re.sub(r"^[^\u4e00-\u9fffA-Za-z0-9]+", "", model)
        known = re.search(
            r"(DeepSeek(?:-V[\d.]+|[\d.\-]*)|GLM(?:-[\d.]+)?|锦策Pro|Hunyuan-Turbo|Kimi(?:-[\d.]+)?)",
            model,
        )
        if known:
            model = known.group(1)
        summary = _clean_summary(m.group(5))
        if model and summary:
            out[model] = summary
    return out


def _match_model_name(a: str, b: str) -> bool:
    a = (a or "").strip()
    b = (b or "").strip()
    if not a or not b:
        return False
    return a == b or a.startswith(b) or b.startswith(a)


def parse_sidebar_text(text: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    pattern = re.compile(
        r"([^\n]{1,40}?)\s*历史命中率\s*(\d+)\s*%\s*置信度\s*(\d+)\s*%\s*(偏多|偏空|看多|看空)",
        re.S,
    )
    compact = re.sub(r"[ \t]+", "", text)
    compact = compact.replace("\r", "")
    for m in pattern.finditer(text.replace("\r", "")):
        model = re.sub(r"\s+", "", m.group(1).split("\n")[-1]).strip()
        model = re.sub(r".*(各模型逻辑判断|各模型详细判断)", "", model)
        if not model:
            continue
        rows.append({
            "model": model,
            "hit": int(m.group(2)),
            "conf": int(m.group(3)),
            "dir": m.group(4),
            "summary": "",
        })
    if rows:
        return rows
    pattern2 = re.compile(
        r"([\u4e00-\u9fffA-Za-z0-9][\u4e00-\u9fffA-Za-z0-9.\- ]{0,36}?)"
        r"历史命中率(\d+)%置信度(\d+)%(偏多|偏空|看多|看空)"
    )
    for m in pattern2.finditer(compact):
        model = m.group(1).strip()
        if "各模型" in model:
            continue
        rows.append({
            "model": model,
            "hit": int(m.group(2)),
            "conf": int(m.group(3)),
            "dir": m.group(4),
            "summary": "",
        })
    return rows


def walk_json_models(obj: Any, acc: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    if acc is None:
        acc = []
    if isinstance(obj, dict):
        hit = _first_key(obj, ("历史命中率", "hitRate", "hit_rate", "winRate", "accuracy", "hit"))
        conf = _first_key(obj, ("置信度", "confidence", "conf"))
        direction = _first_key(obj, ("方向", "direction", "bias", "side", "signal", "trend"))
        model = _first_key(obj, ("模型", "modelName", "model_name", "model", "llmName", "name"))
        summary = _first_key(obj, (
            "摘要", "summary", "abstract", "reason", "logic", "judgment", "content",
            "逻辑", "判断", "观点", "说明", "logicText", "reasonText", "judgmentText",
            "modelLogic", "modelSummary", "signalDesc", "desc",
        ))
        if hit is not None and conf is not None and direction is not None and model:
            d = map_direction(str(direction))
            if d is None and str(direction) in ("1", "-1"):
                d = int(direction)
            acc.append({
                "model": str(model),
                "hit": _to_ratio(hit),
                "conf": _to_ratio(conf),
                "dir_value": d,
                "dir": str(direction),
                "summary": _clean_summary(str(summary)) if summary else "",
                "variety": _first_key(obj, ("品种", "variety", "productName", "instrumentName", "symbolName")),
                "code": _first_key(obj, ("合约", "instrument", "product", "symbol", "code")),
            })
        for v in obj.values():
            walk_json_models(v, acc)
    elif isinstance(obj, list):
        for item in obj:
            walk_json_models(item, acc)
    return acc


def _first_key(obj: dict, keys: tuple[str, ...]) -> Any:
    lower = {str(k).lower(): v for k, v in obj.items()}
    for k in keys:
        if k in obj and obj[k] not in (None, ""):
            return obj[k]
        if k.lower() in lower and lower[k.lower()] not in (None, ""):
            return lower[k.lower()]
    return None


def _to_ratio(v: Any) -> float | None:
    """页面 52 / 52% 与接口 0.52 都写成 0.52，不再放大 100 倍。"""
    if v is None or v == "":
        return None
    raw = v
    text = str(v).replace("%", "").strip() if not isinstance(v, (int, float)) else v
    if text == "":
        return None
    try:
        n = float(text)
    except (TypeError, ValueError):
        return None
    if isinstance(raw, str):
        raw = raw.replace("%", "").strip()
    # 0.52、1.0 已是比例；52、52%、1（页面上的 1%）是百分数
    already_ratio = isinstance(raw, float) or (isinstance(raw, str) and "." in str(raw))
    if not (already_ratio and n <= 1):
        n = n / 100.0
    if n < 0:
        return None
    return round(n, 4)


def _fmt_ratio(v: Any) -> str:
    n = _to_ratio(v)
    if n is None:
        return ""
    text = f"{float(n):.4f}".rstrip("0")
    if text.endswith("."):
        text += "00"
    whole, frac = text.split(".", 1)
    if len(frac) < 2:
        frac = frac.ljust(2, "0")
    return f"{whole}.{frac}"


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(CSV_HEADER)
        for r in rows:
            writer.writerow([
                r.get("time", ""),
                r.get("session", ""),
                r.get("board", ""),
                r.get("name", ""),
                r.get("model", ""),
                _fmt_ratio(r.get("hit", "")),
                _fmt_ratio(r.get("conf", "")),
                r.get("direction", ""),
                r.get("summary", ""),
                r.get("huihui", ""),
            ])


# 登录按钮的可见文字是「登录」或「登录 →」，外层不一定是 button。
_PASSWORD_FORM_JS = r"""
() => {
  const shown = (el) => {
    if (!el) return false;
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 20 && rect.height > 10;
  };
  for (const el of document.querySelectorAll('input')) {
    const type = (el.getAttribute('type') || '').toLowerCase();
    const placeholder = el.getAttribute('placeholder') || '';
    if ((type === 'password' || placeholder.includes('密码')) && shown(el)) return true;
  }
  return false;
}
"""

_CLICK_EXACT_JS = r"""
(label) => {
  const norm = (s) => (s || '').replace(/\s+/g, '');
  const want = norm(label);
  let best = null;
  let bestArea = 0;
  for (const el of document.querySelectorAll('button, a, div, span, li, [role="tab"]')) {
    if (norm(el.innerText || '') !== want) continue;
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 16 || rect.height < 10 || rect.width > 500) continue;
    const area = rect.width * rect.height;
    if (area > bestArea) {
      best = el;
      bestArea = area;
    }
  }
  if (!best) return false;
  best.click();
  return true;
}
"""

_LOGIN_BUTTON_JS = r"""
(doClick) => {
  const norm = (s) => (s || '').replace(/\s+/g, '');
  const shown = (el) => {
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return false;
    const rect = el.getBoundingClientRect();
    return rect.width >= 16 && rect.height >= 12;
  };
  let best = null;
  let bestWidth = 0;
  for (const el of document.querySelectorAll('button, a, div, span, [role="button"]')) {
    const text = norm(el.innerText || el.textContent || '');
    if (!text.startsWith('登录') || text.length > 6) continue;
    if (!shown(el)) continue;
    const width = el.getBoundingClientRect().width;
    if (width > bestWidth && width < 700) {
      best = el;
      bestWidth = width;
    }
  }
  if (!best) return false;
  if (doClick) best.click();
  return true;
}
"""

_LOGIN_BUTTON_DEBUG_JS = r"""
() => {
  const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const out = [];
  for (const el of document.querySelectorAll('button, a, div, span')) {
    const text = norm(el.innerText || '');
    if (!text.includes('登录') || text.length > 16) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 8 || rect.height < 8) continue;
    out.push(text + ' ' + Math.round(rect.width) + 'x' + Math.round(rect.height));
    if (out.length >= 6) break;
  }
  return out.join(' | ');
}
"""


class Scraper:
    def __init__(self, cfg: dict[str, Any], session_key: str, scheduled: bool = False) -> None:
        self.cfg = cfg
        self.session_key = session_key
        self.session_label = SESSION_LABEL[session_key]
        self.scheduled = scheduled
        self.page = None
        self.context = None
        self.api_hits: list[dict[str, Any]] = []
        self.shot_index = 0
        self._radar = None
        self._keep_browser_open = False
        self._cdp_browser = None
        self._chrome_proc: subprocess.Popen[Any] | None = None
        self._chrome_log = LOG_DIR / "chrome_cdp.log"

    def screenshot(self, tag: str) -> None:
        if not self.page:
            return
        self.shot_index += 1
        path = LOG_DIR / f"shot_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{self.shot_index}_{tag}.png"
        try:
            self.page.screenshot(path=str(path), full_page=False)
            log(f"截图: {path.name}")
        except Exception as exc:
            log(f"截图失败: {exc}")

    def _host_url(self, host: Any | None = None) -> str:
        h = host if host is not None else self.page
        try:
            return getattr(h, "url", "") or ""
        except Exception:
            return ""

    def _is_detail_url(self, host: Any | None = None) -> bool:
        return "cai3-detail" in self._host_url(host).lower()

    def on_detail_page(self) -> bool:
        for host in self.hosts():
            if self._is_detail_url(host):
                return True
        return self._quick_any(("各模型逻辑判断", "各模型详细判断"), exact=False)

    def hosts(self) -> list[Any]:
        """主页面 + 所有 iframe，避免按钮在子 frame 里点不到。"""
        items: list[Any] = []
        if self.context:
            items.extend(self.context.pages)
        if self.page and self.page not in items:
            items.insert(0, self.page)
        frames: list[Any] = []
        for host in list(items):
            try:
                frames.extend(host.frames)
            except Exception:
                pass
        seen = set()
        out: list[Any] = []
        for h in items + frames:
            try:
                key = id(h)
            except Exception:
                continue
            if key in seen:
                continue
            seen.add(key)
            out.append(h)
        out.sort(key=lambda h: 1 if self._is_detail_url(h) else 0)
        return out

    def attach_best_page(self) -> None:
        if not self.context:
            return
        pages = list(self.context.pages)
        if not pages:
            return

        def rank(p: Any) -> tuple[int, int]:
            url = (p.url or "").lower()
            if "/cai3" in url or "aisppage=" in url:
                score = 100
            elif "bbs.zhqh.com.cn" in url and "/login" not in url:
                score = 80
            elif "activetab=ai-arena" in url or "aistrategy" in url or "control-panel" in url:
                score = 60
            elif "/login" in url:
                score = 0
            else:
                score = 10
            return (score, pages.index(p))

        best = max(pages, key=rank)
        if rank(best)[0] >= 60:
            if self.page is not best:
                log(f"切换到页面: {best.url}")
            self.page = best
            return
        for p in reversed(pages):
            url = (p.url or "").lower()
            if "/login" in url:
                continue
            try:
                if p.get_by_text("信号雷达").count() or p.get_by_text("AI竞技场").count():
                    if self.page is not p:
                        log(f"切换到页面: {p.url}")
                    self.page = p
                    return
            except Exception:
                continue
        if self.page not in pages:
            self.page = pages[-1]

    def _visible_match(self, host: Any, text: str, exact: bool) -> Any | None:
        try:
            loc = host.get_by_text(text, exact=exact)
            n = loc.count()
        except Exception:
            return None
        for i in range(n):
            el = loc.nth(i)
            try:
                if el.is_visible():
                    return el
            except Exception:
                continue
        return None

    def visible(self, text: str, exact: bool = True, timeout: int = 3000) -> bool:
        return self.wait_any((text,), timeout=timeout, exact=exact)

    def _quick_any(self, texts: tuple[str, ...], exact: bool = False) -> bool:
        for host in self.prefer_hosts():
            for text in texts:
                if self._visible_match(host, text, exact):
                    self._radar = host
                    return True
        return False

    def wait_any(self, texts: tuple[str, ...], timeout: int = 3000, exact: bool = False) -> bool:
        deadline = datetime.now().timestamp() + timeout / 1000
        while datetime.now().timestamp() < deadline:
            if self._quick_any(texts, exact):
                return True
            self.wait_ms(50)
        return False

    def prefer_hosts(self) -> list[Any]:
        hosts = self.hosts()
        if self._radar is not None:
            return [self._radar] + [h for h in hosts if h is not self._radar]
        return hosts

    def _safe_click(self, el: Any, label: str) -> bool:
        """右侧栏可能挡住按钮，不用滚到视口，被拦截时改 force / JS 点击。"""
        try:
            el.click(timeout=600, force=True)
            log(f"点击: {label}")
            return True
        except Exception:
            pass
        try:
            el.evaluate("node => node.click()")
            log(f"脚本点击: {label}")
            return True
        except Exception:
            return False

    def click_text(self, text: str, exact: bool = True, timeout: int = 15000) -> bool:
        deadline = datetime.now().timestamp() + timeout / 1000
        last_err = ""
        while datetime.now().timestamp() < deadline:
            for host in self.hosts():
                el = self._visible_match(host, text, exact)
                if el is None:
                    continue
                try:
                    if self._safe_click(el, text):
                        return True
                except Exception as exc:
                    last_err = str(exc)
                    continue
            self.wait_ms(250)
        log(f"点击失败 [{text}]: {last_err or '未找到可见节点'}")
        return False

    def click_regex(self, pattern: str, timeout: int = 8000) -> bool:
        rx = re.compile(pattern)
        deadline = datetime.now().timestamp() + timeout / 1000
        while datetime.now().timestamp() < deadline:
            for host in self.hosts():
                try:
                    loc = host.get_by_text(rx)
                    for i in range(loc.count()):
                        el = loc.nth(i)
                        if not el.is_visible():
                            continue
                        if self._safe_click(el, pattern):
                            return True
                except Exception:
                    continue
                try:
                    btn = host.get_by_role("button", name=rx)
                    for i in range(btn.count()):
                        el = btn.nth(i)
                        if not el.is_visible():
                            continue
                        if self._safe_click(el, pattern):
                            return True
                except Exception:
                    continue
            self.wait_ms(250)
        return False

    def js_click(self, script: str, label: str) -> bool:
        for host in self.prefer_hosts():
            try:
                if host.evaluate(script):
                    self._radar = host
                    log(f"脚本点击: {label}")
                    return True
            except Exception:
                continue
        return False

    def js_click_arg(self, script: str, arg: Any, label: str) -> bool:
        for host in self.prefer_hosts():
            try:
                if host.evaluate(script, arg):
                    self._radar = host
                    log(f"脚本点击: {label}")
                    return True
            except Exception:
                continue
        return False

    def on_response(self, response) -> None:
        try:
            url = response.url
            ct = (response.headers or {}).get("content-type", "")
            if "json" not in ct.lower() and "json" not in url.lower():
                return
            if response.status != 200:
                return
            data = response.json()
        except Exception:
            return
        found = walk_json_models(data)
        if found:
            self.api_hits.extend(found)
            log(f"接口命中 {len(found)} 条: {url[:120]}")

    def wait_ms(self, ms: int) -> None:
        if self.page:
            self.page.wait_for_timeout(ms)

    def ui(self) -> Any:
        for host in self.hosts():
            if self._is_detail_url(host):
                continue
            try:
                if host.get_by_text("信号雷达", exact=False).count() > 0 and (
                    host.get_by_text("查看详情", exact=False).count() > 0
                    or host.get_by_text("最高置信", exact=False).count() > 0
                    or host.get_by_text("已订阅", exact=False).count() > 0
                ):
                    return host
            except Exception:
                continue
        markers = ("信号雷达", "最高置信", "查看详情", "热门信号", "进入")
        for host in self.hosts():
            if self._is_detail_url(host):
                continue
            for m in markers:
                try:
                    if host.get_by_text(m, exact=False).count() > 0:
                        return host
                except Exception:
                    continue
        return self.page

    def is_login_page(self) -> bool:
        url = (self.page.url or "").lower()
        if "/login" in url:
            return True
        return self.visible("密码登录", timeout=1500) or self.visible("欢迎回来", timeout=800)

    def is_logged_in(self) -> bool:
        url = (self.page.url or "").lower()
        if "/cai3" in url or ("bbs.zhqh.com.cn" in url and "/login" not in url):
            return True
        if "control-panel" in url or "aistrategy" in url:
            return True
        return (
            self.visible("信号雷达", timeout=800)
            or self.visible("AI竞技场", timeout=800)
            or self.visible("进入 AI优选", exact=False, timeout=800)
        )

    def _radar_url(self) -> str:
        return str(self.cfg.get("radar_url") or RADAR_URL).strip()

    def _open_radar_page(self) -> None:
        url = self._radar_url()
        log(f"打开信号雷达: {url}")
        try:
            self.page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception as exc:
            log(f"打开信号雷达失败: {exc}")
        self.wait_ms(1200)
        self.attach_best_page()

    def _drop_saved_login(self) -> None:
        """清掉浏览器里保存的登录态，避免直接打开竞技场时会话失效。"""
        try:
            if self.context:
                self.context.clear_cookies()
                log("已清除旧登录状态")
        except Exception as exc:
            log(f"清除旧登录状态失败: {exc}")

    def _clear_page_storage(self) -> None:
        try:
            self.page.evaluate(
                "() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }"
            )
            log("已清除页面本地登录缓存")
        except Exception as exc:
            log(f"清除页面缓存失败: {exc}")

    def _open_login_page(self) -> None:
        login_url = str(self.cfg.get("login_url") or "").strip()
        if not login_url:
            raise RuntimeError("config.json 未配置 login_url")
        log(f"打开登录页: {login_url}")
        try:
            self.page.goto(login_url, wait_until="domcontentloaded", timeout=60000)
        except Exception as exc:
            log(f"打开登录页失败: {exc}")
        self.wait_ms(800)
        self.attach_best_page()

    def login_if_needed(self, force: bool = False) -> None:
        """停在登录页时用账号密码登录。force=True 时先清登录态并打开登录页。"""
        if force:
            self._drop_saved_login()
            self._open_login_page()
            if not self.is_login_page():
                self._clear_page_storage()
                self._open_login_page()
        if not self.is_login_page():
            if force:
                log("未看到登录表单，改为打开信号雷达")
            return
        log("当前在登录页")
        phone = str(self.cfg.get("phone") or "").strip()
        password = str(self.cfg.get("password") or "").strip()
        auto_login = str(self.cfg.get("auto_login", True)).lower() not in ("0", "false", "no")
        if auto_login and phone and password:
            self._auto_login(phone, password)
            if not self.is_login_page():
                return
            log("自动登录后仍在登录页，改为等待手动登录")
        timeout = int(self.cfg.get("manual_login_timeout_sec") or 180)
        log(f"请在浏览器中手动登录，最多等 {timeout} 秒")
        deadline = datetime.now().timestamp() + timeout
        while datetime.now().timestamp() < deadline:
            if not self.is_login_page():
                log("检测到已离开登录页")
                self.attach_best_page()
                return
            self.wait_ms(1000)
        self.screenshot("login_timeout")
        if self.scheduled or bool(self.cfg.get("headless")):
            raise RuntimeError("等待手动登录超时")
        self._keep_browser_open = True
        log("等待超时，手动试跑模式下浏览器保持打开")

    def open_arena(self, relogin: bool = False) -> None:
        """每次都先用账号密码登录，再直接打开信号雷达。"""
        del relogin
        self.login_if_needed(force=True)
        if self.is_login_page():
            self.screenshot("login_still_on_page")
            raise RuntimeError("账号密码登录后仍停在登录页")
        self._open_radar_page()
        if self.is_login_page():
            log("打开信号雷达后又回到登录页，重新登录")
            self.login_if_needed(force=True)
            if self.is_login_page():
                self.screenshot("login_still_on_page")
                raise RuntimeError("重新登录后仍停在登录页")
            self._open_radar_page()

    def _set_action_timeout(self, ms: int) -> None:
        try:
            if self.page:
                self.page.set_default_timeout(ms)
                self.page.set_default_navigation_timeout(ms)
        except Exception:
            pass

    def _auto_login(self, phone: str, password: str) -> None:
        """等密码表单和登录按钮都显示出来再填、再点。地址变成登录页不等于表单已经可点。"""
        log("使用配置账号自动登录")
        self._set_action_timeout(8000)
        try:
            for attempt in (1, 2):
                if attempt > 1:
                    log("登录未完成，重新打开登录页再试一次")
                    self._open_login_page()
                if not self._wait_password_form():
                    continue
                self._fill_login(phone, password)
                self._tick_agreement()
                if self._submit_login():
                    return
            log("自动登录未离开登录页")
        finally:
            self._set_action_timeout(30000)

    def _login_eval(self, script: str, arg: Any = None) -> Any:
        if not self.page:
            return None
        try:
            if arg is None:
                return self.page.evaluate(script)
            return self.page.evaluate(script, arg)
        except Exception:
            return None

    def _wait_password_form(self, timeout: float = 20) -> bool:
        """密码框出现才算表单打开。只有「密码登录」几个字时，先点它再继续等。"""
        deadline = time.time() + timeout
        announced = False
        next_click = 0.0
        while time.time() < deadline:
            if self._login_eval(_PASSWORD_FORM_JS):
                log("密码登录表单已显示")
                return True
            if not announced:
                log("等待密码登录表单")
                announced = True
            if time.time() >= next_click and self._login_eval(_CLICK_EXACT_JS, "密码登录"):
                log("点击: 密码登录")
                next_click = time.time() + 2
            self.wait_ms(400)
        log("密码登录表单未出现")
        self.screenshot("login_form_not_ready")
        return False

    def _fill_login(self, phone: str, password: str) -> None:
        if not self._fill_first(
            phone,
            (
                lambda: self.page.get_by_placeholder("请输入手机号").first,
                lambda: self.page.locator("input:visible").first,
            ),
        ):
            log("填写手机号失败")
        if not self._fill_first(
            password,
            (
                lambda: self.page.locator("input[type='password']:visible").first,
                lambda: self.page.get_by_placeholder("请输入密码").first,
            ),
        ):
            log("填写密码失败")

    def _fill_first(self, value: str, locators: tuple[Any, ...]) -> bool:
        for loc in locators:
            try:
                loc().fill(value, timeout=5000)
                return True
            except Exception:
                continue
        return False

    def _submit_login(self) -> bool:
        """按钮文字是「登录」或「登录 →」，而且经常不是 button 角色。等它可见后再点。"""
        if not self._wait_login_button():
            return False
        deadline = time.time() + 20
        next_click = 0.0
        while time.time() < deadline:
            self.attach_best_page()
            if not self.is_login_page():
                log(f"登录成功: {self.page.url}")
                return True
            if time.time() >= next_click:
                if self._login_eval(_LOGIN_BUTTON_JS, True):
                    log("点击: 登录")
                else:
                    log("登录按钮暂时不可点，继续等")
                next_click = time.time() + 3
            self.wait_ms(400)
        log("登录后 20 秒内未离开登录页")
        return False

    def _wait_login_button(self, timeout: float = 15) -> bool:
        deadline = time.time() + timeout
        announced = False
        while time.time() < deadline:
            if self._login_eval(_LOGIN_BUTTON_JS, False):
                log("登录按钮已显示")
                return True
            if not announced:
                log("等待登录按钮")
                announced = True
            self.wait_ms(400)
        detail = self._login_eval(_LOGIN_BUTTON_DEBUG_JS) or "页面上没有登录字样"
        log(f"登录按钮未出现: {detail}")
        self.screenshot("login_button_missing")
        return False

    def _agreement_state(self) -> dict[str, Any] | None:
        """只读检查协议是否已勾选，避免重复点击把已选项取消。"""
        script = r"""
        () => {
          const norm = (s) => (s || '').replace(/\s+/g, '');
          const checkedOf = (root) => {
            if (!root) return false;
            const input = root.querySelector('input[type="checkbox"], input[type="radio"]');
            if (input && (input.checked || input.getAttribute('aria-checked') === 'true')) return true;
            if (root.querySelector('.van-checkbox__icon--checked, .el-checkbox__input.is-checked, .ant-checkbox-checked, .is-checked')) return true;
            const cls = String(root.className || '');
            if (/van-checkbox--checked|is-checked|ant-checkbox-wrapper-checked/.test(cls)) return true;
            const aria = root.getAttribute && root.getAttribute('aria-checked');
            return aria === 'true';
          };
          const find = () => {
            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            let n;
            while ((n = walker.nextNode())) {
              if (norm(n.textContent).includes('我已阅读并同意')) return n;
            }
            return null;
          };
          const textNode = find();
          if (!textNode || !textNode.parentElement) return { found: false };
          const textEl = textNode.parentElement;
          let root = textEl.closest('.van-checkbox, .el-checkbox, .ant-checkbox-wrapper, label');
          if (!root) {
            let p = textEl;
            for (let i = 0; i < 5 && p; i++) {
              if (p.querySelector && p.querySelector('input[type="checkbox"], input[type="radio"], .van-checkbox__icon, .el-checkbox__inner')) {
                root = p;
                break;
              }
              p = p.parentElement;
            }
          }
          if (!root) return { found: true, checked: false, reason: 'no-root' };
          const icon = root.querySelector('.van-checkbox__icon, .el-checkbox__inner, .ant-checkbox-inner');
          const rect = (icon || root).getBoundingClientRect();
          return {
            found: true,
            checked: checkedOf(root),
            cls: String((icon || root).className || '').slice(0, 120),
            x: rect.left + rect.width / 2,
            y: rect.top + rect.height / 2,
          };
        }
        """
        for host in self.hosts():
            try:
                result = host.evaluate(script)
            except Exception:
                continue
            if isinstance(result, dict) and result.get("found"):
                return result
        return None

    def _tick_agreement(self) -> None:
        """点协议左侧圆圈。按文字外框往左偏会点空，要点图标本身并确认已勾上。"""
        click_script = r"""
        () => {
          const norm = (s) => (s || '').replace(/\s+/g, '');
          const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          let textNode = null;
          let n;
          while ((n = walker.nextNode())) {
            if (norm(n.textContent).includes('我已阅读并同意')) {
              textNode = n;
              break;
            }
          }
          if (!textNode || !textNode.parentElement) return false;
          const textEl = textNode.parentElement;
          let root = textEl.closest('.van-checkbox, .el-checkbox, .ant-checkbox-wrapper, label');
          if (!root) {
            let p = textEl;
            for (let i = 0; i < 5 && p; i++) {
              if (p.querySelector && p.querySelector('input[type="checkbox"], input[type="radio"], .van-checkbox__icon, .el-checkbox__inner')) {
                root = p;
                break;
              }
              p = p.parentElement;
            }
          }
          const icon = root && root.querySelector('.van-checkbox__icon, .el-checkbox__inner, .ant-checkbox-inner, .el-checkbox__input');
          if (icon) {
            icon.click();
            return true;
          }
          const range = document.createRange();
          range.selectNodeContents(textNode);
          const tr = range.getBoundingClientRect();
          const y = (tr.top + tr.bottom) / 2;
          for (const dx of [16, 24, 32]) {
            const hit = document.elementFromPoint(Math.max(1, tr.left - dx), y);
            if (!hit) continue;
            const r = hit.getBoundingClientRect();
            if (r.width > 36 || r.height > 36) continue;
            hit.click();
            return true;
          }
          if (root) {
            root.click();
            return true;
          }
          return false;
        }
        """
        state = self._agreement_state()
        if state and state.get("checked"):
            log("已勾选协议")
            return
        clicked = False
        for host in self.hosts():
            try:
                if host.evaluate(click_script):
                    clicked = True
                    break
            except Exception:
                continue
        self.wait_ms(300)
        state = self._agreement_state()
        if state and state.get("checked"):
            log("已勾选协议")
            return
        if not clicked and state and state.get("x") is not None:
            try:
                self.page.mouse.click(float(state["x"]), float(state["y"]))
                clicked = True
            except Exception:
                pass
            self.wait_ms(300)
            state = self._agreement_state()
            if state and state.get("checked"):
                log("已勾选协议")
                return
        if clicked:
            log(f"勾选协议后仍未选中: {(state or {}).get('cls') or '无状态'}")
        else:
            log("勾选协议失败: 未找到协议圆圈")

    def on_youxuan_list(self) -> bool:
        if self.on_detail_page():
            return False
        return self.wait_any(("信号雷达",), timeout=2000, exact=False) and self._quick_any(
            ("晨间瞻势", "晨间趋势", "暮夜研判"), exact=False
        )

    def goto_youxuan(self) -> None:
        self.attach_best_page()
        if self.on_youxuan_list():
            log("已在 AI 优选列表页")
            return
        if "/cai3" not in (self.page.url or "").lower():
            self._open_radar_page()
        if self.on_youxuan_list():
            log("已进入 AI 优选")
            return
        if self.wait_any(("信号雷达",), timeout=12000, exact=False) and self._quick_any(
            ("晨间瞻势", "晨间趋势", "暮夜研判"), exact=False
        ):
            log("已进入 AI 优选")
            return
        if self.on_detail_page():
            log("进入后停在品种详情，返回列表")
            if not self.js_click(JS_BACK_TO_LIST, "返回箭头"):
                try:
                    self.page.go_back(wait_until="domcontentloaded", timeout=5000)
                except Exception:
                    pass
            self.wait_ms(600)
        if self.on_youxuan_list():
            log("已进入 AI 优选")
            return
        self.screenshot("youxuan_not_ready")
        raise RuntimeError("打开信号雷达后未看到信号雷达")

    def select_session(self) -> None:
        label = self.session_label
        switched = False
        for host in self.hosts():
            try:
                result = host.evaluate(JS_CLICK_SCOPE_TAB, label)
            except Exception:
                continue
            if isinstance(result, dict) and result.get("ok"):
                if result.get("skipped"):
                    log(f"{label} 已是当前会话，无需切换")
                else:
                    log(f"脚本切换会话: {label}")
                switched = True
                break
        if not switched:
            names = [label]
            if "晨间" in label:
                names.extend(["晨间瞻势", "晨间趋势"])
            tried = set()
            for alt in names:
                if alt in tried:
                    continue
                tried.add(alt)
                if self.click_text(alt, timeout=2500):
                    switched = True
                    break
        if not switched:
            self.screenshot("session_click_fail")
            raise RuntimeError(f"找不到「{label}」")
        self.wait_ms(300)
        if self.visible("信号已发布", exact=False, timeout=2500) or self.visible("已验证", exact=False, timeout=400):
            log("页面显示信号已发布")
        log(f"已切换到 {label}")

    def dismiss_popups(self) -> None:
        if self._quick_any(("模型观点",), exact=False):
            if self.js_click(JS_CLOSE_POPUP, "关闭模型观点"):
                self.wait_ms(150)
            else:
                try:
                    self.page.keyboard.press("Escape")
                except Exception:
                    pass

    def on_list_page(self) -> bool:
        self.dismiss_popups()
        if self.on_detail_page():
            return False
        return self._quick_any(("最高置信", "查看详情", "信号雷达"), exact=False)

    def enter_detail(self, labels: list[str], name: str) -> bool:
        if not labels:
            return False
        if self.js_click_arg(JS_CLICK_VARIETY, labels, f"品种 {name}"):
            return True
        for host in self.prefer_hosts():
            try:
                if host.evaluate(JS_CLICK_VARIETY, labels):
                    self._radar = host
                    log(f"脚本点击: 品种 {name}")
                    return True
            except Exception:
                continue
        for label in labels:
            if re.fullmatch(r"[☆★✓×]+", label):
                continue
            for host in self.prefer_hosts():
                try:
                    loc = host.get_by_text(label, exact=False)
                    n = loc.count()
                except Exception:
                    continue
                best = None
                best_area = 10**9
                for i in range(n):
                    el = loc.nth(i)
                    try:
                        if not el.is_visible():
                            continue
                        txt = (el.inner_text() or "").replace("\n", "").replace(" ", "")
                        if not _title_starts_with(txt, label):
                            continue
                        if len(txt) > max(len(label) + 8, 16):
                            continue
                        box = el.bounding_box() or {}
                        w = float(box.get("width") or 0)
                        h = float(box.get("height") or 0)
                        area = w * h
                        if area <= 8 or w >= 320 or h >= 56:
                            continue
                        if area < best_area:
                            best = el
                            best_area = area
                    except Exception:
                        continue
                if best is not None and self._safe_click(best, f"品种 {name}"):
                    return True
        return False

    def collapse_expanded_logic(self) -> None:
        for _ in range(2):
            self.js_click(JS_COLLAPSE_LOGIC, "收起查看逻辑")
            self.wait_ms(120)

    def scroll_to_card(self, labels: list[str]) -> None:
        for host in self.prefer_hosts():
            try:
                if host.evaluate(JS_SCROLL_TO_CARD, labels):
                    self._radar = host
                    self.wait_ms(200)
                    return
            except Exception:
                continue

    def click_detail_button(self, labels: list[str], name: str) -> bool:
        if self.js_click_arg(JS_CLICK_DETAIL, labels, f"查看详情 {name}"):
            return True
        for host in self.prefer_hosts():
            try:
                if host.evaluate(JS_CLICK_DETAIL, labels):
                    self._radar = host
                    log(f"脚本点击: 查看详情 {name}")
                    return True
            except Exception:
                continue
        return False

    def try_open_detail(self, labels: list[str], name: str) -> bool:
        for attempt in range(3):
            self.collapse_expanded_logic()
            self.scroll_to_card(labels)
            if self.enter_detail(labels, name):
                self.wait_ms(700)
                if self.on_detail_page():
                    return True
            self.collapse_expanded_logic()
            if self.click_detail_button(labels, name):
                self.wait_ms(700)
                if self.on_detail_page():
                    return True
            if attempt < 2:
                log(f"{name} 第{attempt + 1}次未进入详情，重试")
                self.wait_ms(300)
        return False

    def ensure_list_page(self) -> None:
        if self.on_list_page():
            return
        log("不在品种列表，尝试返回")
        self.back_to_list()

    def back_to_list(self) -> None:
        self.dismiss_popups()
        if self._quick_any(("最高置信", "已订阅"), exact=False) and not self.on_detail_page():
            self.collapse_expanded_logic()
            return
        if self.js_click(JS_BACK_TO_LIST, "返回箭头"):
            if self.wait_any(("最高置信", "已订阅"), timeout=2500, exact=False):
                self.collapse_expanded_logic()
                self.wait_ms(250)
                return
        try:
            self.page.go_back(wait_until="domcontentloaded", timeout=5000)
        except Exception:
            pass
        if not self.wait_any(("最高置信", "已订阅"), timeout=1500, exact=False):
            self.goto_youxuan()
            self.select_session()
        self.collapse_expanded_logic()
        self.wait_ms(250)

    def wait_card_markers(self, timeout: int = 1500) -> bool:
        ok = self.wait_any(("最高置信", "查看详情", "模型方向"), timeout=timeout, exact=False)
        if not ok:
            log("等待卡片标记超时")
        return ok

    def dump_card_hosts(self) -> None:
        for i, host in enumerate(self.prefer_hosts()):
            url = getattr(host, "url", "") or ""
            try:
                info = host.evaluate(JS_DEBUG_CARDS)
                log(f"卡片诊断[{i}] {info}")
            except Exception as exc:
                log(f"卡片诊断[{i}] url={url[:80]} 失败: {exc}")

    def _eval_cards(self) -> list[dict[str, str]]:
        best_rows: list[dict[str, str]] = []
        best_host = None
        for host in self.hosts():
            try:
                rows = host.evaluate(JS_LIST_CARDS) or []
            except Exception:
                continue
            if len(rows) > len(best_rows):
                best_rows = rows
                best_host = host
        if best_host is not None:
            self._radar = best_host
        return best_rows

    def scroll_cards(self) -> None:
        ui = self.ui()
        try:
            ui.mouse.wheel(0, -12000)
        except Exception:
            try:
                self.page.mouse.wheel(0, -12000)
            except Exception:
                pass
        self.wait_ms(250)
        last = -1
        for _ in range(10):
            n = len(self._eval_cards())
            if n == last and _ > 0:
                break
            last = n
            try:
                ui.mouse.wheel(0, 900)
            except Exception:
                try:
                    self.page.mouse.wheel(0, 900)
                except Exception:
                    pass
            self.wait_ms(350)
        try:
            ui.mouse.wheel(0, -12000)
        except Exception:
            try:
                self.page.mouse.wheel(0, -12000)
            except Exception:
                pass
        self.wait_ms(250)

    def list_cards(self) -> list[dict[str, str]]:
        if self.on_detail_page():
            log("列表识别时仍在详情，先返回")
            self.back_to_list()
        self.dismiss_popups()
        self.js_click(JS_COLLAPSE_LOGIC, "收起查看逻辑")
        self.wait_card_markers(timeout=2000)
        self.scroll_cards()
        cards = self._eval_cards()
        if not cards:
            self.dump_card_hosts()
            if self.on_detail_page():
                self.back_to_list()
                self.wait_card_markers(timeout=2000)
                self.scroll_cards()
                cards = self._eval_cards()
        log(f"识别到卡片 {len(cards)} 张")
        if cards:
            preview = ", ".join(
                f"{c.get('name', '')}({c.get('clickName', '')})" for c in cards[:8]
            )
            log(f"卡片预览: {preview}{'...' if len(cards) > 8 else ''}")
        return cards

    def click_board(self, board: str) -> bool:
        self.dismiss_popups()
        if self.on_detail_page() or not self.on_list_page():
            self.back_to_list()
        for attempt in range(3):
            if self.on_detail_page():
                self.back_to_list()
            clicked = False
            ui = self.ui()
            try:
                if ui.evaluate(JS_CLICK_BOARD, board):
                    log(f"脚本点击: 板块 {board}")
                    clicked = True
            except Exception as exc:
                log(f"板块脚本点击失败 [{board}]: {exc}")
            if not clicked and self.js_click_arg(JS_CLICK_BOARD, board, f"板块 {board}"):
                clicked = True
            if not clicked:
                if attempt < 2:
                    self.wait_ms(500)
                    continue
                try:
                    probe = ui.evaluate(JS_BOARD_PROBE)
                    log(f"未找到板块 {board}，页面标签: {probe}")
                except Exception as exc:
                    log(f"未找到板块 {board}，探针失败: {exc}")
                return False
            self.wait_ms(600)
            if self.on_detail_page():
                log(f"点击板块 {board} 进了详情，返回后重试")
                self.back_to_list()
                continue
            self.wait_card_markers(timeout=1500)
            return True
        log(f"未找到板块 {board}")
        return False

    def _fill_summaries_from_sidebar(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not rows:
            return rows
        sidebar_text = ""
        for host in self.prefer_hosts():
            try:
                sidebar_text = host.evaluate(JS_SIDEBAR_TEXT) or ""
            except Exception:
                continue
            if sidebar_text.count("历史命中率") >= 2:
                break
        summaries = parse_sidebar_summaries(sidebar_text)
        if not summaries:
            return rows
        for row in rows:
            model = str(row.get("model") or "").strip()
            old = (row.get("summary") or "").strip()
            for key, summary in summaries.items():
                if not _match_model_name(model, key):
                    continue
                if len(summary) > len(old):
                    row["summary"] = summary
                break
        return rows

    def _fill_summaries_from_api(self, rows: list[dict[str, Any]], variety: str = "") -> list[dict[str, Any]]:
        if not rows or not self.api_hits:
            return rows
        variety = (variety or "").strip()
        for row in rows:
            if (row.get("summary") or "").strip():
                continue
            model = str(row.get("model") or "").strip()
            for hit in reversed(self.api_hits):
                hit_variety = str(hit.get("variety") or "").strip()
                if variety and hit_variety and variety not in hit_variety and hit_variety not in variety:
                    continue
                hit_model = str(hit.get("model") or "").strip()
                if not hit_model:
                    continue
                if not (hit_model == model or hit_model.startswith(model) or model.startswith(hit_model)):
                    continue
                summary = _clean_summary(str(hit.get("summary") or ""))
                if summary:
                    row["summary"] = summary
                    break
        return rows

    def _read_signal_clock(self) -> str:
        for host in self.prefer_hosts():
            try:
                text = host.evaluate(JS_READ_SIGNAL_TIME, self.session_label) or ""
            except Exception:
                continue
            if text:
                self._radar = host
                return str(text)
        return ""

    def _probe_signal_clock(self) -> str:
        """列表页没有信号时间时，打开黑色系第一个品种看本次会话的信号时间。"""
        try:
            if not self.click_board("黑色系"):
                return ""
            cards = self.list_cards()
            if not cards:
                return ""
            item = cards[0]
            name = (item.get("name") or "").strip()
            click = (item.get("clickName") or name).strip()
            labels = [x for x in _click_labels(name, click) if x and not re.fullmatch(r"[☆★✓×]+", x)]
            if not self.try_open_detail(labels, name):
                return ""
            self.wait_ms(500)
            text = self._read_signal_clock()
            self.back_to_list()
            return text
        except Exception as exc:
            log(f"核对信号时间失败: {exc}")
            try:
                self.back_to_list()
            except Exception:
                pass
            return ""

    def session_is_updated(self) -> tuple[bool, str]:
        signal_text = self._read_signal_clock()
        if not signal_text:
            log("列表页没有信号时间，打开第一个品种核对")
            signal_text = self._probe_signal_clock()
        clock = parse_signal_clock(signal_text)
        if clock is None:
            return False, "未读到信号时间"
        shown = clock.strftime("%Y-%m-%d %H:%M")
        if signal_is_fresh(self.session_key, clock):
            return True, shown
        return False, f"信号时间 {shown}，不是今天的{self.session_label}"

    def extract_huihui_body(self) -> str:
        """详情页「辉辉信号」标题下面的正文。"""
        best = ""
        for _ in range(2):
            got = ""
            clicked = False
            for host in self.prefer_hosts():
                try:
                    result = host.evaluate(JS_EXTRACT_HUIHUI) or {}
                except Exception:
                    continue
                if isinstance(result, str):
                    text, did_click = result, False
                else:
                    text = str(result.get("text") or "")
                    did_click = bool(result.get("clicked"))
                if len(text) > len(got):
                    got = text
                    self._radar = host
                clicked = clicked or did_click
            if len(got) > len(best):
                best = got
            if not clicked:
                break
            self.wait_ms(400)
        body = _clean_huihui(best)
        if body:
            log(f"辉辉信号正文 {len(body)} 字")
        else:
            log("未读到辉辉信号正文")
        return body

    def extract_models(self, variety: str = "") -> list[dict[str, Any]]:
        if self._quick_any(("模型观点",), exact=False):
            self.dismiss_popups()
            return []
        rows: list[dict[str, Any]] = []
        deadline = datetime.now().timestamp() + 5
        while datetime.now().timestamp() < deadline:
            for host in self.prefer_hosts():
                try:
                    found = host.evaluate(JS_EXTRACT_MODELS) or []
                except Exception:
                    continue
                if len(found) > len(rows):
                    rows = found
                    self._radar = host
                if len(rows) >= MODEL_COUNT:
                    return self._fill_summaries_from_api(
                        self._fill_summaries_from_sidebar(rows), variety
                    )
            self.wait_ms(80)
        if rows:
            return self._fill_summaries_from_api(
                self._fill_summaries_from_sidebar(rows), variety
            )
        for host in self.prefer_hosts():
            try:
                text = host.evaluate(JS_SIDEBAR_TEXT) or ""
                parsed = parse_sidebar_text(text)
                if len(parsed) > len(rows):
                    rows = parsed
            except Exception:
                continue
        return self._fill_summaries_from_api(
            self._fill_summaries_from_sidebar(rows), variety
        )

    def scrape_detail(self, name: str, board: str, now: str, click_name: str = "") -> list[dict[str, Any]]:
        name = _canonical_name(name, click_name)
        self.ensure_list_page()
        if not self.on_list_page():
            self.click_board(board)
            self.wait_ms(400)
        labels = [x for x in _click_labels(name, click_name) if x and not re.fullmatch(r"[☆★✓×]+", x)]
        if not self.try_open_detail(labels, name):
            log(f"{name} 未能进入详情")
            self.screenshot(f"fail_{name}")
            return []
        if self._quick_any(("模型观点",), exact=False):
            log(f"{name} 点到了模型弹窗，已关闭")
            self.dismiss_popups()
            return []
        if not self.wait_any(("各模型逻辑判断", "各模型详细判断"), timeout=6000, exact=False):
            log(f"{name} 点击后未进入详情")
            self.js_click(JS_COLLAPSE_LOGIC, "收起查看逻辑")
            self.screenshot(f"empty_{name}")
            return []
        self.wait_ms(500)
        models = self.extract_models(name)
        if not models:
            log(f"{name} 未读到模型数据")
            self.screenshot(f"empty_{name}")
        elif len(models) != MODEL_COUNT:
            log(f"{name} 读到 {len(models)} 个模型，期望 {MODEL_COUNT}")
        huihui = self.extract_huihui_body() if models else ""
        out = []
        for m in models:
            direction = map_direction(str(m.get("dir") or ""))
            if direction is None:
                continue
            model_name = str(m.get("model") or "")
            out.append({
                "time": now,
                "session": self.session_label,
                "board": board,
                "name": name,
                "model": model_name,
                "hit": m.get("hit", ""),
                "conf": m.get("conf", ""),
                "direction": direction,
                "summary": _clean_summary(str(m.get("summary") or "")),
                "huihui": huihui if _is_jince_pro(model_name) else "",
            })
        if huihui and not any(r.get("huihui") for r in out):
            log(f"{name} 辉辉信号正文未写入（没有锦策Pro行）")
        self.back_to_list()
        return out

    def scrape_all(self) -> list[dict[str, Any]]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        all_rows: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for board in BOARDS:
            log(f"板块: {board}")
            if not self.click_board(board):
                log(f"未找到板块 {board}，跳过")
                continue
            cards = self.list_cards()
            items = []
            for c in cards:
                raw_name = (c.get("name") or "").strip()
                raw_click = (c.get("clickName") or raw_name).strip()
                name = _canonical_name(raw_name, raw_click)
                if not _valid_variety_name(name):
                    continue
                items.append({"name": name, "clickName": raw_click or name})
            names = [x["name"] for x in items]
            log(f"{board} 品种 {len(names)} 个: {', '.join(names[:12])}{'...' if len(names) > 12 else ''}")
            if not names:
                self.screenshot(f"no_cards_{board}")
                continue
            for item in items:
                name = item["name"]
                click_name = item["clickName"]
                key = (board, name)
                if key in seen:
                    continue
                seen.add(key)
                log(f"抓取 {board} / {name}" + (f" (点 {click_name})" if click_name != name else ""))
                try:
                    rows = self.scrape_detail(name, board, now, click_name=click_name)
                    all_rows.extend(rows)
                    log(f"  {name}: {len(rows)} 条模型")
                except Exception as exc:
                    log(f"  {name} 失败: {exc}")
                    self.screenshot(f"fail_{name}")
                    try:
                        self.back_to_list()
                        self.click_board(board)
                    except Exception:
                        pass
        return all_rows

    def click_variety_name(self, name: str, click_name: str = "") -> bool:
        """点卡片左上角品种名进入详情，不要点「查看逻辑」。"""
        labels = [x for x in _click_labels(name, click_name) if x and not re.fullmatch(r"[☆★✓×]+", x)]
        return self.enter_detail(labels, name)

    def _apply_desktop_viewport(self) -> None:
        """按云服务器一样锁定 1440×900、缩放 1。本机 Windows 缩放会把页面压成手机宽度。"""
        if not self.page:
            return
        try:
            cdp = self.context.new_cdp_session(self.page)
            cdp.send(
                "Emulation.setDeviceMetricsOverride",
                {
                    "width": 1440,
                    "height": 900,
                    "deviceScaleFactor": 1,
                    "mobile": False,
                },
            )
            info = self.page.evaluate(
                "() => ({w: window.innerWidth, h: window.innerHeight, dpr: window.devicePixelRatio})"
            )
            log(f"桌面视口 {info}")
        except Exception as exc:
            log(f"设置桌面视口失败: {exc}")

    def close_browser(self) -> None:
        ctx = self.context
        self.context = None
        self.page = None
        if ctx:
            try:
                for pg in list(ctx.pages):
                    try:
                        pg.close()
                    except Exception:
                        pass
                ctx.close()
            except Exception as exc:
                log(f"关闭网页失败: {exc}")
        if self._cdp_browser:
            try:
                self._cdp_browser.close()
            except Exception:
                pass
            self._cdp_browser = None
        self._kill_chrome_proc()
        log("已关闭网页")

    def _kill_chrome_proc(self) -> None:
        proc = self._chrome_proc
        self._chrome_proc = None
        if not proc:
            return
        if sys.platform == "win32":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    timeout=15,
                    capture_output=True,
                    text=True,
                    errors="replace",
                )
            except Exception:
                pass
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        fp = getattr(proc, "_jince_log_fp", None)
        if fp:
            try:
                fp.close()
            except Exception:
                pass

    def _clear_profile_locks(self) -> None:
        for name in ("SingletonLock", "SingletonSocket", "SingletonCookie", "lockfile"):
            p = PROFILE_DIR / name
            try:
                if p.exists() or p.is_symlink():
                    p.unlink()
                    log(f"已删除残留锁: {name}")
            except Exception as exc:
                log(f"无法删除锁 {name}: {exc}")
        default = PROFILE_DIR / "Default"
        for name in ("Current Session", "Current Tabs", "Last Session", "Last Tabs"):
            p = default / name
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        sessions = default / "Sessions"
        if sessions.is_dir():
            for p in sessions.iterdir():
                try:
                    if p.is_file():
                        p.unlink()
                except Exception:
                    pass

    def _kill_profile_chrome(self) -> None:
        """结束占用本配置目录的 Chrome / Edge。系统 Edge 不叫 chrome.exe，只杀 chrome 会留下锁。"""
        if sys.platform != "win32":
            return
        marker = str(PROFILE_DIR).replace("'", "''")
        ps = (
            "Get-CimInstance Win32_Process -Filter "
            "\"Name='chrome.exe' OR Name='msedge.exe' OR Name='msedgewebview2.exe'\" | "
            f"Where-Object {{ $_.CommandLine -like '*{marker}*' }} | "
            "ForEach-Object { "
            "Write-Output ($_.Name + ' pid=' + $_.ProcessId); "
            "Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue "
            "}"
        )
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                timeout=20,
                capture_output=True,
                text=True,
                errors="replace",
            )
            killed = (result.stdout or "").strip()
            if killed:
                log("已结束占用配置目录的浏览器:\n" + killed)
        except Exception as exc:
            log(f"清理残留浏览器失败: {exc}")

    def _cdp_ready(self, port: int) -> bool:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1) as resp:
                return resp.status == 200
        except (urllib.error.URLError, TimeoutError, OSError):
            return False

    def _find_chrome_exe(self) -> Path | None:
        import os

        base = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
        for pattern in ("chromium-*/chrome-win64/chrome.exe", "chromium-*/chrome-win/chrome.exe"):
            matches = sorted(base.glob(pattern), reverse=True)
            if matches:
                return matches[0]
        for exe in (
            Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("PROGRAMFILES", "")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Google/Chrome/Application/chrome.exe",
        ):
            if exe.is_file():
                return exe
        return None

    def _reset_cdp_pages(self, ctx: Any) -> None:
        pages = list(ctx.pages)
        for pg in pages[1:]:
            try:
                pg.close()
            except Exception:
                pass
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            if (page.url or "").lower() not in ("", "about:blank"):
                log(f"清空残留页: {page.url}")
                page.goto("about:blank", timeout=8000)
        except Exception:
            pass
        self.page = page

    def _launch_via_cdp(self, p: Any, headless: bool, chromium_args: list[str]) -> Any:
        chrome = self._find_chrome_exe()
        if not chrome:
            raise RuntimeError("找不到 chrome.exe，请运行 install.bat")
        port = int(self.cfg.get("cdp_port") or 9222)
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        cmd = [
            str(chrome),
            f"--remote-debugging-port={port}",
            "--remote-debugging-address=127.0.0.1",
            "--remote-allow-origins=*",
            f"--user-data-dir={PROFILE_DIR}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-crash-reporter",
            "--disable-session-crashed-bubble",
            "--hide-crash-restore-bubble",
            *chromium_args,
        ]
        if headless:
            cmd.append("--headless=new")
        log(f"CDP 模式: {chrome} 端口 {port}")
        for attempt in (1, 2):
            self._kill_chrome_proc()
            self._kill_profile_chrome()
            time.sleep(0.4)
            self._clear_profile_locks()
            self._chrome_proc = _spawn_chrome(cmd, self._chrome_log)
            time.sleep(0.6)
            code = self._chrome_proc.poll()
            if code is None:
                break
            tail = _read_tail(self._chrome_log)
            if attempt == 1 and code == 21:
                log("浏览器退出 code=21（配置目录被占用），清理残留 Edge/Chrome 后重试")
                continue
            hint = ""
            if code == 21:
                hint = (
                    "\n退出码 21：chrome_profile 已被另一个 Edge/Chrome 占用。"
                    "请在该服务器结束命令行含 chrome_profile 的 msedge.exe，再删掉 lockfile。"
                    "本机若没有 Playwright 自带 Chromium，会退回系统 Edge。"
                )
            raise RuntimeError(f"Chrome 启动后立即退出，code={code}\n{tail}{hint}")
        last_err: Exception | None = None
        deadline = time.time() + 30
        while time.time() < deadline:
            code = self._chrome_proc.poll() if self._chrome_proc else None
            ready = self._cdp_ready(port)
            if code is not None and not ready:
                # 旧版 Chromium 的启动壳会先退出，真正的浏览器稍晚才打开 9222
                grace = time.time() + 3
                while time.time() < grace and not self._cdp_ready(port):
                    time.sleep(0.2)
                ready = self._cdp_ready(port)
            if ready:
                try:
                    self._cdp_browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                    if code is not None:
                        log(f"Chrome 启动进程已退出 code={code}，调试端口仍可用，继续连接")
                    break
                except Exception as exc:
                    last_err = exc
            elif code is not None:
                tail = _read_tail(self._chrome_log)
                self._kill_chrome_proc()
                raise RuntimeError(
                    f"Chrome 已退出，code={code}（0x{code & 0xFFFFFFFF:08X}），调试端口未就绪\n{tail}"
                )
            else:
                last_err = RuntimeError("127.0.0.1 调试端口尚未就绪")
            time.sleep(0.4)
        else:
            tail = _read_tail(self._chrome_log)
            self._kill_chrome_proc()
            raise RuntimeError(f"CDP 连接失败: {last_err}\nChrome 输出:\n{tail}")
        contexts = self._cdp_browser.contexts
        ctx = contexts[0] if contexts else self._cdp_browser.new_context(
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
        )
        log("CDP 连接成功")
        self._reset_cdp_pages(ctx)
        return ctx

    def _use_cdp_mode(self) -> bool:
        use_cdp = self.cfg.get("use_cdp", True)
        if use_cdp is False:
            return False
        return str(use_cdp).lower() not in ("0", "false", "no")

    def _launch_persistent_context(self, p: Any, headless: bool, chromium_args: list[str]) -> Any:
        if self._use_cdp_mode():
            log("use_cdp=true，直接使用 CDP 模式（跳过 launch）")
            return self._launch_via_cdp(p, headless, chromium_args)
        base: dict[str, Any] = {
            "user_data_dir": str(PROFILE_DIR),
            "headless": headless,
            "viewport": {"width": 1440, "height": 900},
            "locale": "zh-CN",
            "args": chromium_args,
        }
        try:
            log("启动浏览器: 内置 Chromium")
            ctx = p.chromium.launch_persistent_context(**base)
            log("浏览器已启动: 内置 Chromium")
            return ctx
        except Exception as exc:
            log(f"Playwright launch 失败，自动改用 CDP 模式: {exc}")
            return self._launch_via_cdp(p, headless, chromium_args)

    def run(self, relogin: bool = False, login_only: bool = False) -> Path | None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                "未安装 playwright。请先双击 install.bat"
            ) from exc

        LOG_DIR.mkdir(parents=True, exist_ok=True)
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        raw_out = str(self.cfg.get("output_dir") or "").strip()
        out_dir = Path(os.path.expandvars(raw_out)).expanduser() if raw_out else default_output_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        headless = bool(self.cfg.get("headless"))
        chromium_args = [
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--force-device-scale-factor=1",
            "--window-size=1440,900",
            "--window-position=0,0",
        ]

        with sync_playwright() as p:
            try:
                self.context = self._launch_persistent_context(p, headless, chromium_args)
                self.context.on("response", self.on_response)
                self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
                self._apply_desktop_viewport()
                self.open_arena(relogin=relogin)
                if login_only:
                    log("仅登录模式完成，登录态已保存到 chrome_profile")
                    return None
                self.goto_youxuan()
                self.select_session()
                if self.scheduled:
                    fresh, info = self.session_is_updated()
                    if not fresh:
                        log(f"信号尚未更新: {info}")
                        return None
                    log(f"信号已更新: {info}")
                rows = self.scrape_all()
                if not rows:
                    self.screenshot("no_rows")
                    if self.scheduled:
                        log("没有抓到数据，本次不算更新完成")
                        return None
                day = datetime.now().strftime("%Y%m%d")
                csv_path = unique_csv_path(out_dir, self.session_label, day)
                write_csv(csv_path, rows)
                log(f"写出 {len(rows)} 行 -> {csv_path}")
                return csv_path
            finally:
                if not self._keep_browser_open:
                    self.close_browser()


def is_trading_day(dt: datetime | None = None) -> bool:
    """周末休市，不采集。"""
    dt = dt or datetime.now()
    return dt.weekday() < 5


def main() -> int:
    global _log_fp
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="锦策 AI 优选原始明细采集")
    parser.add_argument("--session", default="auto", help="morning / night / auto")
    parser.add_argument("--config", default=str(CONFIG_PATH), help="config.json 路径")
    parser.add_argument(
        "--scheduled",
        action="store_true",
        help="计划任务模式：周末跳过；信号未更新则每 10 分钟重试，成功或开盘后退出",
    )
    parser.add_argument(
        "--relogin",
        action="store_true",
        help="兼容旧参数；现在每次运行都会先用账号密码登录",
    )
    parser.add_argument(
        "--login-only",
        action="store_true",
        help="只打开浏览器登录并保存，不采集",
    )
    args = parser.parse_args()

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    _log_fp = log_path.open("w", encoding="utf-8")
    try:
        if args.scheduled and not is_trading_day():
            log("周末休市，跳过采集")
            return 0
        session_key = resolve_session(args.session)
        log(f"会话={SESSION_LABEL[session_key]} 日志={log_path}")
        cfg = load_config(Path(args.config))
        if not args.scheduled or args.login_only:
            path = Scraper(cfg, session_key, scheduled=args.scheduled).run(
                relogin=args.relogin,
                login_only=args.login_only,
            )
            if args.login_only:
                log("登录完成")
            else:
                log(f"完成: {path}")
            return 0

        open_label = market_open_label(session_key)
        while True:
            if reached_market_open(session_key):
                log(f"已到{open_label}开盘，退出")
                return 0
            try:
                path = Scraper(cfg, session_key, scheduled=True).run(
                    relogin=args.relogin,
                    login_only=False,
                )
            except Exception:
                log(traceback.format_exc())
                path = None
            if path:
                log(f"更新完成，退出: {path}")
                return 0
            if reached_market_open(session_key):
                log(f"已到{open_label}开盘，退出")
                return 0
            remain = (market_open_dt(session_key) - datetime.now()).total_seconds()
            if remain < RETRY_SECONDS:
                log(f"距{open_label}开盘还有 {int(max(remain, 0))} 秒，不再重试")
                if remain > 0:
                    time.sleep(remain)
                log(f"已到{open_label}开盘，退出")
                return 0
            log("更新失败，10 分钟后重试")
            time.sleep(RETRY_SECONDS)
    except Exception:
        log(traceback.format_exc())
        return 1
    finally:
        if _log_fp:
            _log_fp.close()
            _log_fp = None


if __name__ == "__main__":
    sys.exit(main())
