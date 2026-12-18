"""
scraper.py - 競馬スクレイピング・分析処理統制オーケストレータークラス
"""

import os
import json
import random
import time
import logging
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Optional, Any, Union
from concurrent.futures import ThreadPoolExecutor, as_completed

from src.core.parsing.fetcher import NkFetcher
from src.core.reporting.writer import NkWriter
from src.core.parsing.formatter import NkFormatter
from src.core.verification.analyzer import NkAnalyzer
from src.core.verification.report_analyzer import NkReportAnalyzer
from src.constants.netkeibatag import JYO_NAME_MAP, EXCLUDE_COURSES, JRA_MAX_COURSE_CODE
from src.core.reporting.generate_personnel_report import generate_daily_personnel_reports
from src.core.simulator.backtest_engine import SimulationEngine
from src.core.simulator.venue_rule_finder import VenueRuleFinder
from src.core.reporting.logic_generator import NkLogicGenerator
from src.core.verification.prediction_verifier import NkPredictionVerifier
from src.core.simulator.daily_bias_analyzer import DailyBiasAnalyzer
from src.workflows.verification_workflow import run_verification_workflow

from .all_html_dump import fetch_js_html, NkPlaywrightClient, NkPlaywrightClientManager, BlockedAccessError
from .horse_index import HorseIndex, build_index_from_data, parse_updated_at


from src.utils.date_utils import (
    get_today_jst,
    get_yesterday_date,
    normalize_date_format,
    determine_target_date,
)
from src.utils.text_utils import (
    get_race_num_from_id,
    get_course_code_from_id,
    is_nar_race_id,
)

logger = logging.getLogger(__name__)

DEFAULT_BASE_DIR = "data"
SELECTOR_HORSE_DB = "table.db_h_race_results||競走データがありません"
SELECTOR_KAISAI_HP = ".RaceList_Body"
SELECTOR_SHUTUBA_HP = ".RaceName"
SELECTOR_RESULT_HP = ".ResultTableWrap"


class NkScraper:
    """
    競馬スクレイピング・分析処理を統制するオーケストレータークラス
    マルチスレッド安全な2スレッド並列アクセスマネージャーを常駐化
    """

    def __init__(self, headless: bool = True, base_dir: str = DEFAULT_BASE_DIR):
        self.fetcher = NkFetcher()
        self.writer = NkWriter()
        self.formatter = NkFormatter()
        self.analyzer = NkAnalyzer()
        self.headless = headless
        self.base_dir = base_dir
        self.block_detected = False  # 🌟 403/400検知用サーキットブレーカー
        self.horse_index = HorseIndex(base_dir=base_dir)
        self.deferred_horses = []  # プロフィール欠損で後回しにした馬ID
        
        # 🌟 マルチスレッド対応 Playwright マネージャーを保持
        self.pw_mgr = NkPlaywrightClientManager(headless=self.headless)
        os.makedirs(self.base_dir, exist_ok=True)

    def close(self):
        """馬インデックスを保存し、全スレッドの Playwright ブラウザを一括破棄"""
        try:
            self.horse_index.save()
            if self.deferred_horses:
                logger.info(
                    f"⏸️ プロフィール欠損で後回しにした馬: {len(self.deferred_horses)}頭 "
                    f"(余裕のある日に補完取得してください)"
                )
        except Exception as e:
            logger.warning(f"馬インデックス保存失敗: {e}")
        if hasattr(self, "pw_mgr") and self.pw_mgr:
            self.pw_mgr.close_all()

    def is_horse_cache_valid(
        self,
        horse_id: str,
        target_date: str = "",
        is_test: bool = False,
        max_days: int = 5
    ) -> bool:
        """
        馬マスターJSON (data/horses/{horse_id}.json) が存在し、
        そのデータ作成・更新日時 (updated_at) が target_date から 5日未満であるかを判定する。
        5日未満であれば Webスクレイピングをスキップしてキャッシュを利用可能。
        """
        if not horse_id:
            return False

        base_dir = Path("data_test/horses") if is_test else Path("data/horses")
        horse_file = base_dir / f"{horse_id}.json"

        if not horse_file.exists():
            return False

        try:
            with open(horse_file, "r", encoding="utf-8") as fp:
                cached_data = json.load(fp)

            # updated_at は ISO8601 / YYYYMMDD どちらでも解釈する
            ref_date = parse_updated_at(target_date) or datetime.now().date()
            up_date = parse_updated_at(cached_data.get("updated_at"))
            if up_date is None:
                up_date = datetime.fromtimestamp(horse_file.stat().st_mtime).date()
            diff_days = (ref_date - up_date).days
            return 0 <= diff_days < max_days
        except Exception as e:
            logger.warning(f"馬データキャッシュチェックエラー ({horse_id}): {e}")
            return False

    def load_cached_horse_data(self, horse_id: str, is_test: bool = False) -> Optional[Dict[str, Any]]:
        """
        ローカルに保存された馬マスターJSONを読み込む
        """
        base_dir = Path("data_test/horses") if is_test else Path("data/horses")
        horse_file = base_dir / f"{horse_id}.json"
        if not horse_file.exists():
            return None
        try:
            with open(horse_file, "r", encoding="utf-8") as fp:
                return json.load(fp)
        except Exception as e:
            logger.error(f"馬データキャッシュ読み込み失敗 ({horse_file}): {e}")
            return None

    def update_logic_protocols(self, target_date: str = "", is_test: bool = False) -> Dict[str, Path]:
        """
        【蓄積データ化】蓄積されたレース結果JSONと馬データから会場別の最適パラメータ・特例パッチを自動抽出し、
        data/protocols/logic_{会場}.json として構造化JSONデータで自動更新・保存する
        """
        date_str = self.normalize_date_format(target_date) if target_date else get_today_jst()
        results_dir = "data_test/results" if is_test else "data/results"
        horses_dir = "data_test/horses" if is_test else "data/horses"

        sim_engine = SimulationEngine(results_dir=results_dir, horses_dir=horses_dir)
        finder = VenueRuleFinder(sim_engine)
        venue_results = finder.analyze_all_venues()

        saved_paths = {}

        for venue_name, data in venue_results.items():
            if data.get("race_count", 0) == 0:
                continue

            best_cfg = data.get("best_config")
            cfg_dict = vars(best_cfg) if best_cfg and hasattr(best_cfg, "__dict__") else (best_cfg or {})

            # 構造化プロトコルJSONデータ
            protocol_data = {
                "venue_name": venue_name,
                "updated_at": date_str,
                "version": f"v1.8-{date_str}",
                "race_count": data.get("race_count", 0),
                "best_config": cfg_dict,
                "best_stats": data.get("best_stats", {}),
                "patches": data.get("patches", [])
            }

            # data/protocols/logic_{会場}.json へ保存
            saved_json_path = self.writer.save_protocol_json(
                venue_name=venue_name,
                protocol_data=protocol_data,
                is_test=is_test,
            )

            saved_paths[venue_name] = saved_json_path
            logger.info(f"【プロトコルJSON更新完了】{venue_name}: {saved_json_path}")

        return saved_paths

    def _fetch_single_horse(
        self,
        horse_row: Dict[str, Any],
        max_retries: int = 3
    ) -> Dict[str, Any]:
        """
        1頭分の馬データをWebからスクレイピング取得（自動リトライ＆段階的バックオフ、マナーウェイト付き）
        """
        # 1. 🌟 [最優先チェック] すでにアクセス制限を検知している場合はリトライすら行わず即スキップ
        if self.block_detected:
            return {}
        
        horse_id = horse_row.get("horse_id", "")
        horse_url = horse_row.get("horse_url", "")
        horse_name = horse_row.get("horse_name", "")

        if not horse_url or not horse_id:
            return {}

        logger.info(f"🌐 [並行取得] 馬データをスクレイピング中: {horse_name} ({horse_id})")

        pw_client = self.pw_mgr.get_client()

        for attempt in range(1, max_retries + 1):
            try:
                horse_html = pw_client.fetch_js_html(horse_url, SELECTOR_HORSE_DB)
                if not horse_html:
                    raise ValueError("HTMLの取得結果が空です")

                # 🌟 軽量化: 純構造化データのみを保持
                data: Dict[str, Any] = {
                    "horse_id": horse_id,
                    "horse_name": horse_name,
                    "horse_prof": self.fetcher.fetch_horse_profile(horse_html),
                    "horse_history": self.fetcher.fetch_horse_history(horse_html),
                    # 新馬判定: 戦績テーブルが無く「競走データがありません」表示の馬。
                    # 履歴なしがデータ欠損なのか新馬なのかを後から区別できるようにする
                    "is_new_horse": "競走データがありません" in horse_html,
                    "is_freshly_scraped": True
                }

                # 正常取得後のマナーウェイト (1.5〜2.5秒の間隔制御)
                time.sleep(random.uniform(1.5, 2.5))
                return data

            except Exception as e:
                err_str = str(e)

                # 2. 🌟 [403/400/アクセス制限の判定] ステータスコードで判定し即時停止
                #    (例外文字列の部分一致はURL中の数字並びで誤検知するため使わない)
                if isinstance(e, BlockedAccessError):
                    logger.warning(
                        f"🚨 netkeibaからアクセス制限 ({err_str}) を検知しました。"
                        f"リトライを中止し、以降の全馬詳細取得をスキップ（出馬表のみモードへフォールバック）します。"
                    )
                    self.block_detected = True  # サーキットブレーカー作動
                    break  # 🌟 リトライループを即座に脱出

                # 3. 🌟 [通常のエラー] 従来通りリトライを続行
                logger.warning(
                    f"⚠️ [リトライ {attempt}/{max_retries}] 馬データ取得エラー ({horse_name} / {horse_id}): {e}"
                )
                if attempt < max_retries:
                    backoff = random.uniform(5.0, 10.0)
                    logger.info(f"⏳ {backoff:.1f}秒間一時停止してから再試行します...")
                    time.sleep(backoff)
                else:
                    logger.error(f"❌ 規定回数のリトライ失敗: {horse_name} ({horse_id})")

        # 失敗時または403/400検知時の基本情報返却
        return {
            "horse_id": horse_id,
            "horse_name": horse_name,
            "horse_prof": {},
            "horse_history": [],
        }

    def fetch_race_info_by_id(
        self,
        race_id: str,
        target_date: str = "",
        is_test: bool = False,
        max_workers: int = 1,
        shutuba_only: bool = False,  # 🌟 追加
    ) -> Dict[str, Any]:
        """
        1レース分の出馬表および出走馬データを取得・抽出する。
        5日未満のキャッシュ馬データは自動スキップ。
        未キャッシュ馬は安全な1スレッド並列処理（リトライ＆ウェイト制御付き）で取得。
        """
        results: Dict[str, Any] = {}
        is_nar = self.is_nar_race_id(race_id)
        target_url = self.race_url_from_race_id(race_id, is_nar)

        pw_client = self.pw_mgr.get_client()
        html_contents = pw_client.fetch_js_html(target_url, SELECTOR_SHUTUBA_HP)

        race_info = self.fetcher.fetch_race_info(target_url, html_contents)
        results["race_info"] = race_info

        shutuba_horses = self.fetcher.fetch_shutuba_horse_info(target_url, html_contents)
        if not shutuba_horses:
            logger.warning(f"race_id: {race_id} の出走馬一覧が取得できませんでした (HTML空/タイムアウト)")
            return {}

        results["shutuba_horses"] = shutuba_horses

        # 🌟 shutuba_only モード または アクセス制限検知時 は 馬詳細取得をスキップ
        if shutuba_only or self.block_detected:
            if shutuba_only:
                logger.info(f"⚡ [出馬表のみモード] race_id: {race_id} 馬詳細取得をスキップします")
            results["horse_infos"] = []
            return results

        horses_data_map: Dict[str, Dict[str, Any]] = {}
        uncached_rows: List[Dict[str, Any]] = []
        cached_count = 0

        for horse_row in shutuba_horses:
            horse_id = horse_row.get("horse_id", "")
            horse_name = horse_row.get("horse_name", "")

            if not horse_id:
                continue

            # 🌟【前走チェック】馬インデックス照合で取得要否を判定
            cached_horse = self.load_cached_horse_data(horse_id, is_test=is_test)
            decision, reason = self.horse_index.decide(
                horse_id, cached_horse, target_date=target_date
            )
            if decision in ("skip", "defer") and cached_horse:
                cached_horse["is_freshly_scraped"] = False
                horses_data_map[horse_id] = cached_horse
                cached_count += 1
                if decision == "defer":
                    self.deferred_horses.append(horse_id)
                    logger.info(f"⏸️ 馬DB取得を後回し ({reason}): {horse_name} ({horse_id})")
                else:
                    logger.debug(f"⚡ 馬データキャッシュ適用 ({reason}): {horse_name} ({horse_id})")
                continue
            logger.info(f"🔎 馬DB取得対象 ({reason}): {horse_name} ({horse_id})")

            uncached_rows.append(horse_row)

        scraped_count = len(uncached_rows)

        # 🌟【1スレッド直列取得処理への変更】
        if uncached_rows:
            logger.info(f"🐢 未キャッシュの {scraped_count} 頭の馬データを 1スレッドで順次取得中...")

            for idx, row in enumerate(uncached_rows, start=1):
                h_id = row.get("horse_id", "")
                h_name = row.get("horse_name", "")
                try:
                    logger.info(f"🌐 [{idx}/{scraped_count}] 馬データ取得中: {h_name} ({h_id})")
                    h_data = self._fetch_single_horse(row)
                    if h_data and h_data.get("horse_id"):
                        horses_data_map[h_id] = h_data
                    
                    # アクセス間隔の確保（マナーウェイト）
                    self.wait_idle_time()
                except Exception as e:
                    logger.error(f"馬データ取得中にエラーが発生しました (horse_id={h_id}): {e}")

        # 出走順 (shutuba_horses の順序) に再整列して集計結果を構築
        ordered_horses_data = []
        for horse_row in shutuba_horses:
            h_id = horse_row.get("horse_id", "")
            if h_id in horses_data_map:
                ordered_horses_data.append(horses_data_map[h_id])

        logger.info(
            f"race_id: {race_id} 馬データ処理完了 "
            f"(キャッシュ利用: {cached_count}頭 / 1スレッド直列Web取得: {scraped_count}頭)"
        )
        results["horse_infos"] = ordered_horses_data
        return results

    def fetch_race_result_by_id(self, race_id: str) -> List[Dict[str, Any]]:
        is_nar = self.is_nar_race_id(race_id)
        target_url = self.race_result_url_from_race_id(race_id, is_nar)

        pw_client = self.pw_mgr.get_client()
        html_contents = pw_client.fetch_js_html(target_url, SELECTOR_RESULT_HP)
        return self.fetcher.fetch_race_result(target_url, html_contents)

    def _generate_target_race_ids_from_manual_id(
        self,
        race_id: str,
        race_num_filter: Optional[List[Union[str, int]]] = None
    ) -> List[str]:
        """
        手動指定された race_id (例: 202644120301) から 1〜12レース目までの race_id リストを自動生成する
        """
        clean_id = str(race_id).strip()
        if not clean_id:
            return []

        if len(clean_id) == 12:
            base_id = clean_id[:10]
            start_num = int(clean_id[10:])
        elif len(clean_id) == 10:
            base_id = clean_id
            start_num = 1
        else:
            base_id = clean_id
            start_num = 1

        if race_num_filter:
            nums = [int(n) for n in race_num_filter if str(n).isdigit()]
            return [f"{base_id}{n:02d}" for n in nums]

        if len(clean_id) == 12 and start_num > 1:
            return [f"{base_id}{r:02d}" for r in range(start_num, 13)]
        else:
            return [f"{base_id}{r:02d}" for r in range(1, 13)]

    def scraping_races(
        self,
        input_date: Optional[str] = None,
        course_filter: Optional[List[Union[str, int]]] = None,
        race_num_filter: Optional[List[Union[str, int]]] = None,
        race_id: str = "",
        is_test: bool = False,
        shutuba_only: bool = False,  # 🌟 追加
    ) -> None:
        """
        出馬表データのスクレイピングおよびJSON保存メイン処理 (手動取得モード対応)
        5日未満のキャッシュ馬データは自動スキップして高速化
        """
        logger.info("出馬表のスクレイピングを開始します")
        if race_id:
            target_race_ids = self._generate_target_race_ids_from_manual_id(race_id, race_num_filter)
            logger.info(
                f"🎯【手動取得モード】指定レースID ({race_id}) から {len(target_race_ids)} 件の対象レースIDを自動生成しました: {target_race_ids}"
            )
            target_date = self.normalize_date_format(input_date) if input_date else get_today_jst()
        else:
            target_date = self.determine_target_date(input_date)
            target_race_ids = self.get_target_race_ids(target_date, course_filter, race_num_filter)

        logger.info(f"対象レースID ({len(target_race_ids)}件): {target_race_ids}")

        try:
            for r_id in target_race_ids:
                logger.info(f"race_id: {r_id} の解析開始")
                race_info = self.fetch_race_info_by_id(r_id, target_date=target_date, is_test=is_test, shutuba_only=shutuba_only)
                if not race_info or not race_info.get("race_info") or not race_info.get("shutuba_horses"):
                    logger.warning(f"race_id: {r_id} の出馬表データ取得不全のため保存をスキップします")
                    continue

                info = race_info["race_info"]
                race_track = info.get("race_track", self.get_jyo_name(r_id))
                race_num = info.get("race_num", self.get_race_num_from_id(r_id))

                # 出馬表データをJSON形式で保存 (data/shutuba/YYYY/MM/)
                self.writer.save_shutuba_to_json(
                    race_info_dict=race_info,
                    race_id=r_id,
                    race_track=race_track,
                    race_num=race_num,
                    target_date=target_date,
                    is_test=is_test,
                )

                # 個別馬データマスターJSONの更新保存 (data/horses/{horse_id}.json)
                horse_infos = race_info.get("horse_infos", [])
                for h_info in horse_infos:
                    h_id = h_info.get("horse_id", "")
                    if h_id and h_info.get("is_freshly_scraped", True):
                        self.horse_index.update_from_fetch(h_id, h_info)
                        self.writer.save_horse_to_json(
                            horse_data=h_info,
                            horse_id=h_id,
                            target_date=target_date,
                            is_test=is_test,
                        )

                self.wait_idle_time()
        finally:
            self.close()

    def scraping_results(
        self,
        input_date: Optional[str] = None,
        course_filter: Optional[List[Union[str, int]]] = None,
        race_num_filter: Optional[List[Union[str, int]]] = None,
        race_id: str = "",
        is_test: bool = False,
    ) -> None:
        """
        レース結果のスクレイピングおよび成果物レポート生成メイン処理 (手動取得モード対応)
        """
        logger.info("レース結果のスクレイピングを開始します")
        if race_id:
            target_race_ids = self._generate_target_race_ids_from_manual_id(race_id, race_num_filter)
            logger.info(
                f"🎯【手動取得モード】指定レースID ({race_id}) から {len(target_race_ids)} 件の対象レースIDを自動生成しました: {target_race_ids}"
            )
            target_date = self.normalize_date_format(input_date) if input_date else get_today_jst()
        else:
            target_date = self.determine_target_date(input_date) if input_date else get_yesterday_date()
            target_race_ids = self.get_target_race_ids(target_date, course_filter, race_num_filter)

        logger.info(f"対象レースID ({len(target_race_ids)}件): {target_race_ids}")

        results_by_venue: Dict[str, Dict[str, Any]] = {}
        daily_venue_results: Dict[str, List[Dict[str, Any]]] = {}

        try:
            for r_id in target_race_ids:
                result_info = self.fetch_race_result_by_id(r_id)
                if not result_info or len(result_info) < 3:
                    logger.warning(f"⚠️ race_id: {r_id} の結果データが取得できませんでした (タイムアウト/データなし)")
                    continue

                r_info_dict = result_info[0] if isinstance(result_info[0], dict) else {}
                race_track = r_info_dict.get("race_track") or self.get_jyo_name(r_id)
                race_num = r_info_dict.get("race_num") or self.get_race_num_from_id(r_id)

                actual_date = self.normalize_date_format(r_info_dict.get("target_date", "")) or target_date

                if race_track not in results_by_venue:
                    results_by_venue[race_track] = {}
                    daily_venue_results[race_track] = []

                results_by_venue[race_track][race_num] = result_info
                daily_venue_results[race_track].extend(result_info[2:])

                # レース結果JSON保存 (data/results/YYYY/MM/)
                filename = self.formatter.get_filename_from_race_result(r_id, race_track, race_num)
                self.writer.save_race_result_to_json(result_info, r_id, race_track, race_num, actual_date, filename, is_test)

                # 🌟 出走馬のローカルマスター(data/horses/*.json)へ最新戦績・所属を自動追記
                self.append_race_results_to_horse_masters(result_info, r_id, actual_date, is_test)

                self.wait_idle_time()

            # 1. 当日バイアス解析データの集約 ＆ JSON保存 (data/analysis/bias_{日付}_{会場}.json)
            for venue in results_by_venue.keys():
                logger.info(f"【馬場バイアス解析】{venue} の当日傾向データ(JSON)を作成中...")
                bias_info = DailyBiasAnalyzer.extract_prior_bias(
                    results_dir=Path("data_test/results" if is_test else "data/results"),
                    target_date=target_date,
                    target_track=venue,
                    all_races=None
                )
                if bias_info:
                    clean_bias_info = bias_info.copy()
                    if isinstance(clean_bias_info.get("hot_jockeys"), set):
                        clean_bias_info["hot_jockeys"] = list(clean_bias_info["hot_jockeys"])
                    if isinstance(clean_bias_info.get("hot_stables"), set):
                        clean_bias_info["hot_stables"] = list(clean_bias_info["hot_stables"])

                    self.writer.save_bias_json(target_date, venue, clean_bias_info, is_test=is_test)

            # 2. 騎手・厩舎プロファイル分析の更新
            logger.info(f"【陣営プロファイル分析】{target_date} 全場の騎手・厩舎データを更新中...")
            if generate_daily_personnel_reports is not None:
                generate_daily_personnel_reports(target_date, is_test)

            # 3. 予想検証ワークフローの自動実行 (JSONログ蓄積 ＋ note記事出力)
            logger.info(f"【予想検証実行】{target_date} の予想・結果整合性検証を開始...")
            run_verification_workflow(target_date=target_date, is_test=is_test)

            # 4. 会場別プロトコル(JSON)の自動更新
            logger.info("【プロトコル自動更新】最新結果データに基づく会場別プロトコル(JSON)を更新中...")
            self.update_logic_protocols(target_date=target_date, is_test=is_test)
        finally:
            self.close()

    def get_target_race_ids(
        self,
        date: str,
        course_filter: Optional[List[Union[str, int]]] = None,
        race_num_filter: Optional[List[Union[str, int]]] = None,
    ) -> List[str]:
        results = []
        # 会場指定がある場合は、関係ない側（中央/地方）の一覧取得自体を省略する。
        # 中央開催が無い日に race.netkeiba.com の一覧を引くと、要素待ち
        # タイムアウト（10秒）と警告・デバッグダンプが発生するため。
        targets = [True, False]
        if course_filter:
            codes = [int(str(c).zfill(2)) for c in course_filter if str(c).isdigit()]
            if codes:
                targets = []
                if any(c > 10 for c in codes):
                    targets.append(True)   # 地方
                if any(c <= 10 for c in codes):
                    targets.append(False)  # 中央
        for is_nar in targets:
            try:
                ids = self.get_kaisai_ids(date, is_nar)
            except BlockedAccessError as e:
                logger.error(
                    f"🚨 {'地方' if is_nar else '中央'}の一覧取得でアクセス制限を検知しました: {e}。"
                    "制限を悪化させないため、取得全体を即停止します。"
                    "時間をおいてから再実行してください。"
                )
                raise
            if not ids:
                logger.info(
                    f"{date} は{'地方' if is_nar else '中央'}競馬の開催がありません（スキップ）"
                )
            results.extend(ids)

        results = self.exclude_race_ids(results)

        if results and (course_filter or race_num_filter):
            return self.filtered_race_ids(results, course_filter, race_num_filter)
        return results

    def get_kaisai_ids(self, date: str, is_nar: bool) -> List[str]:
        top_url = self.get_top_page_url(date, is_nar)
        pw_client = self.pw_mgr.get_client()
        html_contents = pw_client.fetch_js_html(top_url, SELECTOR_KAISAI_HP, timeout_ms=3000, quiet_timeout=True)
        return self.fetcher.fetch_kaisai_race_ids(top_url, html_contents)

    def filtered_race_ids(
        self,
        kaisai_ids: List[str],
        course_codes: Optional[List[Union[str, int]]],
        race_nums: Optional[List[Union[str, int]]],
    ) -> List[str]:
        results = kaisai_ids
        if course_codes:
            results = self.filter_race_ids_by_course(results, course_codes)
        if race_nums:
            results = self.filter_race_ids_by_number(results, race_nums)
        return results

    def get_top_page_url(self, target_date: str, is_nar: bool = True) -> str:
        domain = self.netkeiba_domain_from(is_nar)
        return f"https://{domain}.netkeiba.com/top/race_list.html?kaisai_date={target_date}"

    def netkeiba_domain_from(self, is_nar: bool) -> str:
        return "nar" if is_nar else "race"

    def determine_target_date(self, input_date: Optional[str]) -> str:
        return determine_target_date(input_date)

    def get_today_jst(self) -> str:
        return get_today_jst()

    def get_yesterday_date(self) -> str:
        return get_yesterday_date()

    def normalize_date_format(self, date_val: Any) -> str:
        return normalize_date_format(date_val)

    def get_jyo_name(self, kaisai_id: str) -> str:
        if not kaisai_id or len(str(kaisai_id)) < 6:
            return "不明"
        code = str(kaisai_id)[4:6]
        return JYO_NAME_MAP.get(code, "不明")

    def get_race_num_from_id(self, race_id: str) -> str:
        return get_race_num_from_id(race_id)

    def exclude_race_ids(self, kaisai_ids: List[str]) -> List[str]:
        valid_ids_list = []
        for k_id in kaisai_ids:
            actual_course = self.get_jyo_name(k_id)
            if actual_course in EXCLUDE_COURSES:
                logger.info(f"スキップ中: {actual_course}({k_id}) は取得対象外です。")
                continue
            valid_ids_list.append(k_id)
        return valid_ids_list

    def filter_race_ids_by_course(self, race_ids: List[str], target_course_codes: List[Union[str, int]]) -> List[str]:
        if not race_ids:
            return []
        target_codes = [str(c).zfill(2) for c in target_course_codes]
        filtered = [rid for rid in race_ids if get_course_code_from_id(rid) in target_codes]
        return sorted(filtered)

    def is_nar_race_id(self, race_id: str) -> bool:
        return is_nar_race_id(race_id)

    def filter_race_ids_by_number(self, race_ids: List[str], target_nums: List[Union[str, int]]) -> List[str]:
        if not race_ids:
            return []
        target_str_list = [str(n).zfill(2) for n in target_nums]
        filtered = [rid for rid in race_ids if get_race_num_from_id(rid) in target_str_list]
        return sorted(filtered)

    def race_url_from_race_id(self, race_id: str, is_nar: bool) -> str:
        domain = self.netkeiba_domain_from(is_nar)
        return f"https://{domain}.netkeiba.com/race/shutuba.html?race_id={race_id}"

    def race_result_url_from_race_id(self, race_id: str, is_nar: bool) -> str:
        domain = self.netkeiba_domain_from(is_nar)
        return f"https://{domain}.netkeiba.com/race/result.html?race_id={race_id}"

    def wait_idle_time(self) -> None:
        sleep_time = random.uniform(2.5, 5.0)
        time.sleep(sleep_time)

    def update_shutuba_races(
        self,
        input_date: Optional[str] = None,
        course_filter: Optional[List[Union[str, int]]] = None,
        race_num_filter: Optional[List[Union[str, int]]] = None,
        race_id: str = "",
        is_test: bool = False,
    ) -> List[str]:
        """
        【当日直前データ更新モード】
        馬ページへのアクセスを一切行わず、出馬表ページ(1アクセス/R)のみを再スクレイピング。
        既存の data/shutuba/YYYY/MM/*.json の動的項目(天候、馬場状態、馬体重、体重増減、騎手・斤量、取消フラグ)を上書き更新する。
        """
        logger.info("⚡【当日直前データ更新】出馬表の直前情報（天候・馬場・馬体重等）の更新処理を開始します")

        if race_id:
            target_race_ids = self._generate_target_race_ids_from_manual_id(race_id, race_num_filter)
            target_date = self.normalize_date_format(input_date) if input_date else get_today_jst()
        else:
            target_date = self.determine_target_date(input_date)
            target_race_ids = self.get_target_race_ids(target_date, course_filter, race_num_filter)

        logger.info(f"更新対象レースID ({len(target_race_ids)}件): {target_race_ids}")
        updated_paths = []

        try:
            for r_id in target_race_ids:
                logger.info(f"race_id: {r_id} の直前データ再取得中...")

                # 1. 出馬表ページ (1アクセス/レース) のみを取得
                is_nar = self.is_nar_race_id(r_id)
                target_url = self.race_url_from_race_id(r_id, is_nar)
                pw_client = self.pw_mgr.get_client()
                html_contents = pw_client.fetch_js_html(target_url, SELECTOR_SHUTUBA_HP)

                latest_race_info = self.fetcher.fetch_race_info(target_url, html_contents)
                latest_shutuba_horses = self.fetcher.fetch_shutuba_horse_info(target_url, html_contents)

                if not latest_race_info or not latest_shutuba_horses:
                    logger.warning(f"race_id: {r_id} の最新出馬表が取得できなかったためスキップします")
                    continue

                race_track = latest_race_info.get("race_track", self.get_jyo_name(r_id))
                race_num = latest_race_info.get("race_num", self.get_race_num_from_id(r_id))
                d_str = str(target_date).replace("-", "")

                # 2. 既存の出馬表JSONを読み込み
                base_dir = Path("data_test/shutuba") if is_test else Path("data/shutuba")
                yyyy = d_str[:4] if len(d_str) >= 4 else "2026"
                mm = d_str[4:6] if len(d_str) >= 6 else "01"
                r_num_str = str(race_num).zfill(2)
                existing_json_path = base_dir / yyyy / mm / f"{d_str}-{race_track}{r_num_str}R.json"

                existing_data = {}
                if existing_json_path.exists():
                    try:
                        with open(existing_json_path, "r", encoding="utf-8") as fp:
                            existing_data = json.load(fp)
                    except Exception as e:
                        logger.warning(f"既存JSON読み込みエラー ({existing_json_path}): {e}")

                # 3. 動的変化項目の上書きマージ
                # A. レース環境情報 (天候, 馬場状態, 発走時刻)
                r_info = existing_data.get("race_info", {}) if isinstance(existing_data.get("race_info"), dict) else {}
                r_info["weather"] = latest_race_info.get("weather") or r_info.get("weather", "晴")
                r_info["condition"] = latest_race_info.get("condition") or r_info.get("condition", "良")
                if latest_race_info.get("start_time"):
                    r_info["start_time"] = latest_race_info["start_time"]

                existing_data["race_info"] = r_info
                existing_data["weather"] = r_info["weather"]
                existing_data["condition"] = r_info["condition"]

                # B. 出走馬の動的情報 (馬体重, 体重増減, 斤量, 騎手)
                latest_horse_map = {
                    str(h.get("horse_num", "")).zfill(2): h
                    for h in latest_shutuba_horses if isinstance(h, dict)
                }

                ex_horses = existing_data.get("shutuba_horses", [])
                if ex_horses and isinstance(ex_horses, list):
                    for ex_h in ex_horses:
                        if not isinstance(ex_h, dict):
                            continue
                        h_num = str(ex_h.get("horse_num", "")).zfill(2)
                        if h_num in latest_horse_map:
                            new_h = latest_horse_map[h_num]
                            for field in ["horse_weight", "weight_diff", "jockey", "jockey_id", "weight_carried"]:
                                if field in new_h and new_h[field] != "":
                                    ex_h[field] = new_h[field]
                else:
                    existing_data["shutuba_horses"] = latest_shutuba_horses

                # 4. JSONの上書き保存
                saved_path = self.writer.save_shutuba_to_json(
                    race_data=existing_data,
                    race_id=r_id,
                    race_track=race_track,
                    race_num=race_num,
                    target_date=target_date,
                    is_test=is_test,
                )
                logger.info(
                    f"🔄 【直前データ更新完了】{race_track}{r_num_str}R "
                    f"(天候:{r_info['weather']} / 馬場:{r_info['condition']}): {saved_path}"
                )
                updated_paths.append(str(saved_path))

                self.wait_idle_time()

        finally:
            self.close()

        return updated_paths

    def append_race_results_to_horse_masters(
        self,
        result_info: List[Any],
        race_id: str,
        target_date: str,
        is_test: bool = False
    ) -> int:
        """
        【ステップ4】確定レース結果データから、出走全馬のローカルマスター(data/horses/{horse_id}.json)へ
        最新戦績(1走分)および所属・馬主の変更を自動追記・更新する
        """
        if not result_info or len(result_info) < 3:
            return 0

        r_info = result_info[0] if isinstance(result_info[0], dict) else {}
        horse_results = result_info[2:]

        d_str = str(target_date or r_info.get("target_date", "")).replace("-", "")
        race_track = str(r_info.get("race_track", ""))
        race_num = str(r_info.get("race_num", ""))
        race_name = str(r_info.get("race_name", ""))
        race_type = str(r_info.get("race_type", ""))
        race_distance = str(r_info.get("race_distance", ""))
        condition = str(r_info.get("condition", ""))
        weather = str(r_info.get("weather", "晴"))
        num_horses = len(horse_results)

        # ラップから「ペース」欄（前半3F-後半3F）を作成。馬DBの表記に合わせる。
        pace_str = ""
        lap = r_info.get("lap_times") or {}
        if lap.get("distances") and lap.get("pace"):
            dists, pace = lap["distances"], lap["pace"]
            total_dist = dists[-1]

            def cum_at(d):
                prev_d, prev_t = 0, 0.0
                for dd, tt in zip(dists, pace):
                    if dd >= d:
                        return prev_t + (tt - prev_t) * (d - prev_d) / (dd - prev_d) if dd > prev_d else tt
                    prev_d, prev_t = dd, tt
                return pace[-1]

            if total_dist >= 600:
                front3f = cum_at(600)
                back3f = pace[-1] - cum_at(total_dist - 600)
                pace_str = f"{front3f:.1f}-{back3f:.1f}"

        # 上り順位: レース内全馬の上がり3Fから順位を付ける (2026-12-18)。
        # 秒数は会場・馬場・ペースで水準が変わるため、順位の方が条件差に強い。
        closing_ranks = {}
        timed = []
        for h_res in horse_results:
            if isinstance(h_res, dict):
                try:
                    v = float(str(h_res.get("last3f", "")).strip())
                    if 30.0 < v < 45.0:
                        timed.append((v, str(h_res.get("horse_id", "")).strip()))
                except ValueError:
                    pass
        for i, (_v, hid) in enumerate(sorted(timed), start=1):
            closing_ranks[hid] = i

        updated_count = 0

        for h_res in horse_results:
            if not isinstance(h_res, dict):
                continue

            h_id = str(h_res.get("horse_id", "")).strip()
            h_name = str(h_res.get("horse_name", "")).strip()
            if not h_id:
                continue

            # 1. ローカルの馬マスターを読み込み (存在しない場合は骨組みを作成)
            cached_horse = self.load_cached_horse_data(h_id, is_test=is_test) or {
                "horse_id": h_id,
                "horse_name": h_name,
                "horse_prof": {},
                "horse_history": []
            }

            # 2. 最新1走分の戦績データ(Dict)を作成
            w_str = ""
            if h_res.get("horse_weight"):
                diff = str(h_res.get("weight_diff", "0"))
                diff_str = f"({diff})" if not diff.startswith("(") else diff
                w_str = f"{h_res.get('horse_weight')}{diff_str}"

            new_hist_row = {
                "日付": d_str,
                "開催": race_track,
                "天気": weather,
                "R": race_num,
                "レース名": race_name,
                "頭数": str(num_horses),
                "枠番": str(h_res.get("bracket_num", "")),
                "馬番": str(h_res.get("horse_num", "")),
                "オッズ": str(h_res.get("odds", "")),
                "人気": str(h_res.get("popularity", "")),
                "着順": str(h_res.get("rank", "")),
                "騎手": str(h_res.get("jockey", "")),
                "斤量": str(h_res.get("weight_carried", "")),
                "距離": f"{race_type}{race_distance}",
                "馬場": condition,
                "タイム": str(h_res.get("time", "")),
                "着差": str(h_res.get("margin", "")),
                "通過": str(h_res.get("passing_order", "")),
                "ペース": pace_str,
                "上り": str(h_res.get("last3f", "")),
                "上り順位": str(closing_ranks.get(h_id, "")),
                "馬体重": w_str,
                "race_id": race_id,
                "target_date": d_str,
                "race_track": race_track,
                "race_num": race_num,
            }

            # 3. 戦績リスト (horse_history) への追記 (重複チェック)
            history = cached_horse.get("horse_history", [])
            if not isinstance(history, list):
                history = []

            already_exists = False
            for h_item in history:
                if isinstance(h_item, dict):
                    h_date = str(h_item.get("日付", "") or h_item.get("target_date", "")).replace("-", "")
                    h_r = str(h_item.get("R", "") or h_item.get("race_num", ""))
                    h_tr = str(h_item.get("開催", "") or h_item.get("race_track", ""))
                    if h_date == d_str and (h_item.get("race_id") == race_id or (h_tr == race_track and h_r == race_num)):
                        already_exists = True
                        break

            if not already_exists:
                # 配列の先頭（最新）に追加
                history.insert(0, new_hist_row)
                cached_horse["horse_history"] = history

            # 4. プロフィール (調教師・馬主等) の最新動向反映・転厩の自動検知
            prof = cached_horse.get("horse_prof", {})
            if not isinstance(prof, dict):
                prof = {}

            if h_res.get("stable"):
                old_trainer = prof.get("trainer", "")
                new_trainer = h_res["stable"]
                if old_trainer and old_trainer != new_trainer:
                    logger.info(f"🔄 【転厩・所属変更検知】{h_name} ({h_id}): {old_trainer} ➔ {new_trainer}")
                prof["trainer"] = new_trainer
                if h_res.get("stable_id"):
                    prof["stable_id"] = h_res["stable_id"]

            if h_res.get("owner"):
                prof["owner"] = h_res["owner"]

            cached_horse["horse_prof"] = prof

            # 4.5 馬インデックスへ直近出走日を記録し、追記済み戦績と同期 (前走チェック用)
            self.horse_index.update_from_result(h_id, d_str)
            self.horse_index.update_from_cache(h_id, cached_horse)

            # 5. writer 経由で保存 (updated_at と missing_fields が自動更新)
            self.writer.save_horse_to_json(
                horse_id=h_id,
                horse_data=cached_horse,
                target_date=target_date,
                is_test=is_test
            )
            updated_count += 1

        logger.info(f"💾 race_id: {race_id} 出走 {updated_count} 頭のローカル馬マスター(戦績・所属)を追記・更新しました")
        return updated_count