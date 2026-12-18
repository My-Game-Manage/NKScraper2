"""
all_html_dump.py - Playwrightブラウザ自動化・HTMLダンプ取得モジュール (403アンチブロック・マルチスレッド対応)
"""

import logging
import threading
from pathlib import Path
from typing import Optional, List
from playwright.sync_api import sync_playwright

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class BlockedAccessError(RuntimeError):
    """WAF 等によるアクセス制限 (HTTP 400/403) を検知した際に送出する例外。

    判定は例外メッセージの文字列ではなく status_code 属性で行うこと。
    URLや馬IDに "400" 等の並びが含まれる場合の誤検知を防ぐため。
    """

    def __init__(self, status_code: int, url: str):
        self.status_code = status_code
        self.url = url
        super().__init__(f"Access blocked with HTTP {status_code} on URL: {url}")


# 旧名との互換用エイリアス
Blocked403Error = BlockedAccessError


def dump_debug_page(page, prefix: str = "debug_timeout") -> None:
    """エラー発生時やタイムアウト時にページのHTMLとスクリーンショットを保存するデバッグ関数"""
    out_dir = Path("debug_dumps")
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / f"{prefix}.html"
    png_path = out_dir / f"{prefix}.png"
    try:
        html_path.write_text(page.content(), encoding="utf-8")
        page.screenshot(path=str(png_path), full_page=True)
    except Exception as e:
        logger.debug(f"デバッグページダンプ出力エラー: {e}")


class NkPlaywrightClient:
    """
    Playwrightブラウザインスタンスを常駐・再利用し、
    スクレイピング毎のブラウザ起動/停止オーバーヘッドを防止するクライアントクラス。
    User-Agentの偽装、WAF/Bot検知回避ヘッダー設定、403ブロック判定に対応。
    """

    def __init__(
        self,
        headless: bool = True,
        user_agent: str = DEFAULT_USER_AGENT,
        locale: str = "ja-JP",
        timezone_id: str = "Asia/Tokyo",
        block_403: bool = True,
    ):
        self.headless = headless
        self.user_agent = user_agent
        self.locale = locale
        self.timezone_id = timezone_id
        self.block_403 = block_403
        self._playwright = None
        self._browser = None
        self._context = None

    def start(self):
        """ブラウザインスタンスを一回だけ起動して常駐させる"""
        if not self._playwright:
            self._playwright = sync_playwright().start()
            self._browser = self._playwright.chromium.launch(
                headless=self.headless,
                args=["--disable-blink-features=AutomationControlled"],
            )
            self._context = self._browser.new_context(
                user_agent=self.user_agent,
                locale=self.locale,
                timezone_id=self.timezone_id,
                viewport={"width": 1280, "height": 800},
                extra_http_headers={
                    "Accept-Language": "ja-JP,ja;q=0.9,en-US;q=0.8,en;q=0.7",
                },
            )
            # 自動化判定プロパティ (navigator.webdriver) を隠蔽
            self._context.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', { get: () => undefined });"
            )
            logger.info("🚀 Playwrightブラウザインスタンスを常駐開始しました。(User-Agent/Bot回避設定適用済み)")

    def fetch_js_html(self, url: str, selector: str = "", timeout_ms: int = 10000, quiet_timeout: bool = False) -> str:
        """起動済みのブラウザから新しいタブ(Page)のみを開閉してHTMLを取得"""
        if not self._browser:
            self.start()

        page = self._context.new_page()
        try:
            logger.info(f"ページにアクセス中: {url}")
            response = page.goto(url, wait_until="domcontentloaded")

            status = response.status if response is not None else None
            if status in (400, 403) and self.block_403:
                logger.error(f"HTTP {status} を検知したため処理を即中断します: {url}")
                try:
                    dump_debug_page(page, prefix=f"debug_{status}")
                except Exception as dump_err:
                    logger.debug(f"{status}デバッグダンプ保存時のログ: {dump_err}")
                raise BlockedAccessError(status, url)

            if selector:
                try:
                    if "||" in selector:
                        # "CSSセレクタ||代替テキスト" 形式: どちらかが出たら待機終了
                        # (新馬ページは戦績テーブルが無く「競走データがありません」だけ出るため、
                        #  テーブルだけ待つと毎回10秒タイムアウトする)
                        css, alt_text = [x.strip() for x in selector.split("||", 1)]
                        page.wait_for_function(
                            """([css, text]) => document.querySelector(css)
                               || (document.body && document.body.innerText.includes(text))""",
                            arg=[css, alt_text], timeout=timeout_ms)
                    else:
                        page.wait_for_selector(selector, timeout=timeout_ms)
                    logger.info(f"指定要素 ({selector}) の読み込みを確認しました。")
                    # DEBUG時だけ使う
                    # dump_debug_page(page)
                except Exception as e:
                    if quiet_timeout:
                        # 開催なし日の一覧ページ等、要素が無いのが正常なケース
                        logger.info(f"指定要素 ({selector}) はありませんでした（開催なし等として続行）")
                    else:
                        logger.warning(f"指定要素の読み込みを待機タイムアウトしました ({selector}): {e}")
                        dump_debug_page(page)

            return page.content()
        finally:
            page.close()  # タブ(Page)のみを閉じ、ブラウザプロセス自体は維持

    def close(self):
        """全スクレイピング完了時に一括でブラウザを終了破棄"""
        if self._context:
            try:
                self._context.close()
            except Exception:
                pass
            self._context = None
        if self._browser:
            try:
                self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._playwright:
            try:
                self._playwright.stop()
            except Exception:
                pass
            self._playwright = None
        logger.info("🛑 Playwrightブラウザインスタンスを終了しました。")


class NkPlaywrightClientManager:
    """
    マルチスレッド対応 Playwright クライアントマネージャー
    スレッドごとに独立した Playwright ブラウザを隔離管理し、全スレッド終了時に安全に一括破棄する
    """

    def __init__(
        self,
        headless: bool = True,
        user_agent: str = DEFAULT_USER_AGENT,
        locale: str = "ja-JP",
        timezone_id: str = "Asia/Tokyo",
        block_403: bool = True,
    ):
        self.headless = headless
        self.user_agent = user_agent
        self.locale = locale
        self.timezone_id = timezone_id
        self.block_403 = block_403
        self._clients: List[NkPlaywrightClient] = []
        self._lock = threading.Lock()
        self._thread_local = threading.local()

    def get_client(self) -> NkPlaywrightClient:
        """現在のスレッド専用の Playwright クライアントを取得（無ければ作成）"""
        if not hasattr(self._thread_local, "client") or self._thread_local.client is None:
            client = NkPlaywrightClient(
                headless=self.headless,
                user_agent=self.user_agent,
                locale=self.locale,
                timezone_id=self.timezone_id,
                block_403=self.block_403,
            )
            client.start()
            self._thread_local.client = client
            with self._lock:
                self._clients.append(client)
        return self._thread_local.client

    def close_all(self):
        """管理下の全スレッドの Playwright ブラウザを安全に解放・破棄"""
        with self._lock:
            for client in self._clients:
                try:
                    client.close()
                except Exception as e:
                    logger.debug(f"Playwright クライアント破棄中ログ: {e}")
            self._clients.clear()
            if hasattr(self._thread_local, "client"):
                self._thread_local.client = None


# 単発呼び出し用フォールバック関数
def fetch_js_html(url: str, selector: str = "") -> str:
    """単発実行用のフォールバック関数（1回限りの起動/停止）"""
    client = NkPlaywrightClient(headless=True)
    try:
        return client.fetch_js_html(url, selector)
    finally:
        client.close()
