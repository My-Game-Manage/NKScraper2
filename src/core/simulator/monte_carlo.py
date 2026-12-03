"""
src/core/simulator/monte_carlo.py
モンテカルロ法による仮想レース反復シミュレーションおよび結果可視化モジュール
"""

import random
from typing import Any, Dict, List


def generate_rank_stack_bar(
    win_pct: float, top2_pct: float, top3_pct: float, width: int = 15
) -> str:
  """1着・2着・3着・着外の割合を1本のスタックバー文字で表現"""
  p1 = float(win_pct)
  p2 = max(0.0, float(top2_pct) - p1)
  p3 = max(0.0, float(top3_pct) - float(top2_pct))
  p_out = max(0.0, 100.0 - float(top3_pct))

  b1 = int(round(p1 / 100.0 * width))
  b2 = int(round(p2 / 100.0 * width))
  b3 = int(round(p3 / 100.0 * width))
  b_out = max(0, width - (b1 + b2 + b3))

  bar_str = ("█" * b1) + ("▒" * b2) + ("░" * b3) + ("·" * b_out)
  return (
      f"[{bar_str}]"
      f" (1着:{p1:.0f}%/2着:{p2:.0f}%/3着:{p3:.0f}%/着外:{p_out:.0f}%)"
  )


class MonteCarloRaceSimulator:
  """モンテカルロ法による仮想レース反復シミュレータ"""

  def __init__(self, num_simulations: int = 1000):
    self.num_simulations = num_simulations

  def simulate(
      self, race_info: Dict[str, Any], predictions: List[Dict[str, Any]]
  ) -> Dict[str, Any]:
    if not predictions:
      return {}

    stats = {
        str(h["horse_num"]): {
            "wins": 0,
            "top2": 0,
            "top3": 0,
            "top5": 0,
            "out": 0,
            "horse": h,
        }
        for h in predictions
    }

    for _ in range(self.num_simulations):
      sim_scores = []
      for h in predictions:
        base_score = float(h.get("score", 50.0))
        noise = random.gauss(0, 4.0)
        sim_score = base_score + noise
        sim_scores.append((sim_score, str(h["horse_num"])))

      sim_scores.sort(key=lambda x: x[0], reverse=True)

      for rank_idx, (_, h_num) in enumerate(sim_scores, start=1):
        st = stats[h_num]
        if rank_idx == 1:
          st["wins"] += 1
        if rank_idx <= 2:
          st["top2"] += 1
        if rank_idx <= 3:
          st["top3"] += 1
        if rank_idx <= 5:
          st["top5"] += 1
        else:
          st["out"] += 1

    summary = []
    for h in predictions:
      h_num = str(h["horse_num"])
      st = stats[h_num]
      w_pct = (st["wins"] / self.num_simulations) * 100.0
      t2_pct = (st["top2"] / self.num_simulations) * 100.0
      t3_pct = (st["top3"] / self.num_simulations) * 100.0
      t5_pct = (st["top5"] / self.num_simulations) * 100.0
      out_pct = (st["out"] / self.num_simulations) * 100.0

      p1 = w_pct
      p2 = max(0.0, t2_pct - w_pct)
      p3 = max(0.0, t3_pct - t2_pct)

      if w_pct >= 30.0 and t3_pct >= 65.0:
        htype = "🎯 軸鉄板型"
      elif w_pct < 15.0 and t3_pct >= 55.0:
        htype = "🥈 相手・ヒモ型"
      elif w_pct >= 15.0 and (p2 + p3) < 10.0:
        htype = "💣 ピンパー型"
      elif t3_pct < 20.0:
        htype = "🔻 着外濃厚型"
      else:
        htype = "⚖️ 標準型"

      bar = generate_rank_stack_bar(w_pct, t2_pct, t3_pct)

      summary.append({
          "mark": h.get("mark", "−"),
          "horse_num": h_num,
          "bracket_num": h.get("bracket_num", "−"),
          "horse_name": h.get("horse_name", ""),
          "win_pct": round(w_pct, 1),
          "place2_pct": round(p2, 1),
          "place3_pct": round(p3, 1),
          "top3_pct": round(t3_pct, 1),
          "top5_pct": round(t5_pct, 1),
          "out_pct": round(out_pct, 1),
          "stack_bar": bar,
          "horse_type": htype,
      })

    return {"num_simulations": self.num_simulations, "summary": summary}

  def format_mc_simulation_markdown(self, mc_res: Dict[str, Any]) -> str:
    if not mc_res or "summary" not in mc_res:
      return ""

    n_sims = mc_res.get("num_simulations", 1000)
    summary = mc_res.get("summary", [])

    lines = [
        f"## 🎲 モンテカルロ仮想レース試行 ({n_sims}回反復計算) 各着順確率分布 ＆ タイプ分析",
        "",
        (
            "| 印 | 馬番 | 枠 | 馬名 | 1着率 (勝率) | 2着率 | 3着率 | 複勝率"
            " (3着内) | 5着内率 | 着外率 | 着順分布スタックバー | タイプ判定 |"
        ),
        (
            "| :---: | :---: | :---: | :--- | :---: | :---: | :---: | :---:"
            " | :---: | :---: | :---: | :---: |"
        ),
    ]

    for s in summary:
      lines.append(
          f"| **{s['mark']}** | {s['horse_num']} | {s['bracket_num']} |"
          f" **{s['horse_name']}** | **{s['win_pct']}%** | {s['place2_pct']}% |"
          f" {s['place3_pct']}% | **{s['top3_pct']}%** | {s['top5_pct']}% |"
          f" {s['out_pct']}% | `{s['stack_bar']}` | {s['horse_type']} |"
      )

    lines.extend([
        "",
        (
            "> **【着順分布スタックバーの見方】** `█`:1着率 / `▒`:2着率 /"
            " `░`:3着率 / `·`:着外率"
        ),
        (
            "> **【タイプ判定の見方】** 🎯 軸鉄板型 (単勝・軸推奨) / 🥈 相手・ヒモ型"
            " (相手重視) / 💣 ピンパー型 (1着固定or爆発力) / 🔻 着外濃厚型 (軽視)"
        ),
    ])

    return "\n".join(lines)
