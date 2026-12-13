# 競馬予想パイプラインまとめ (2026-12-13時点)

## 日次フロー
1. 出馬表取得: main.py --date YYYYMMDD [--shutuba_only]
   - data/shutuba/ に保存。馬IDから馬DB取得が必要な馬は data/horses/ へ (403/400で即停止、出馬表のみモードへ)
   - チェック: tools/check_horse_data.py --date YYYYMMDD [--fetch] / tools/check_coverage.py --date YYYYMMDD
2. 予想: main.py --predict --date YYYYMMDD
   - 騎手・厩舎プロファイルと前日バイアスは予想時に data/results/ から再集計 (マスター事前生成は不要)
   - ブレンド重み data/blend_model.json を読み、現行スコアと半々で最終スコア化
   - data/predictions/ に予想JSON (logic_version, score_components, features, style_features 記録)
   - note記事生成 (note_prediction_formatter)
3. 結果取得: main.py --result --date YYYYMMDD
   - data/results/ に保存。馬マスターへ戦績追記、馬インデックス更新
   - 会場別プロトコル data/protocols/ を自動再算出 (現在は予想に未反映)
4. 照合・検証: main.py --verify / --analyze_missed
   - 検証レポート、note用検証、取りこぼし1番人気分析
   - 固定指標: tools/evaluate_predictions.py (検査用)

## 定期的に回すもの
- ブレンド重み更新: tools/train_blend_model.py (結果が増えるたび。予想前に回すのが理想)
- 人事分析＆動的マスタ生成: main.py --generate_reports
- ロジックプロトコル更新: main.py --update_logic (結果取得時にも自動)
- 条件別・最適券種マトリクス: main.py --optimize_matrix
- 絞り込みバックテスト: main.py --filter_backtest

## 補完・整備ツール (必要時)
- tools/check_horse_data.py: 欠損馬チェック＆個別取得
- tools/check_coverage.py: 出馬表・結果の対応チェック、ID空欄検知
- tools/build_horse_index.py: 馬インデックス初期構築
- tools/build_personnel_master.py: 騎手・厩舎 名前⇔ID対応表
- tools/backfill_history_from_results.py: 結果から馬戦績へ追記
- tools/migrate_horse_json.py: 馬JSON形式移行 (一回限り、実施済み)
- tools/repredict_range.py: 期間指定の再予想 (検証用)
- tools/optimize_weights.py: 配点倍率の自動探索 (検証用)

## データ置き場
- data/shutuba/ 出馬表 / data/horses/ 馬マスター / data/results/ 結果
- data/predictions/ 予想 / data/protocols/ 会場別プロトコル
- data/horse_index.json 馬インデックス / data/blend_model.json ブレンド重み
- data/personnel_id_master.json 騎手・厩舎ID対応表
