"""
공개 배포본(정적 화면 + 중계 함수)의 계산 테스트. 코드를 node 로 **실제 실행**해 본다.

여기서 막는 것은 에러 없이 틀린 숫자가 나오는 경우다: 100배가 된 평가액, 서로 다른 날끼리
맞춘 상관, 조용히 사라진 종목과 수량.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from core import holdings

ROOT = Path(__file__).resolve().parent.parent
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node 가 없습니다")


def run_node(path, script):
    path.write_text(script, encoding="utf-8")
    done = subprocess.run(["node", str(path)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr[-1500:]
    return json.loads(done.stdout.strip().splitlines()[-1])


@needs_node
def test_시세_중계는_단위와_날짜를_맞추고_빠진_종목을_알린다(tmp_path):
    got = run_node(tmp_path / "market.mjs", f"""
      const m = await import({json.dumps((ROOT / 'api/market.js').as_uri())});
      const meta = {{
        'VOD.L': {{currency: 'GBp', regularMarketPrice: 75, gmtoffset: 0}},
        'IGLN.L': {{currency: 'USD', regularMarketPrice: 75, gmtoffset: 0}},
        '7203.T': {{currency: 'JPY', regularMarketPrice: 75, gmtoffset: 32400}},
      }};
      globalThis.fetch = async (url) => {{
        const s = decodeURIComponent(url.split('/chart/')[1].split('?')[0]);
        if (s === 'DOWN') return {{ok: false, status: 429}};
        return {{ok: true, json: async () => ({{chart: {{result: [{{
          meta: meta[s] || {{currency: 'USD', regularMarketPrice: 1}},
          timestamp: [Date.UTC(2026, 0, 4, 23) / 1000],
          indicators: {{quote: [{{close: [50]}}]}}}}]}}}})}};
      }};
      const call = async (symbols) => {{
        const out = {{}};
        const res = {{setHeader: (k, v) => {{ out.cache = v; }}, status: () => res,
          json: (b) => {{ out.body = b; }}}};
        await m.default({{query: {{symbols: symbols.join(','), history: '1'}}}}, res);
        return out;
      }};
      console.log(JSON.stringify({{
        ok: await call(['VOD.L', 'IGLN.L', '7203.T']),
        down: await call(['AAPL', 'DOWN']),
        many: await call([...Array(42).keys()].map((i) => 'T' + i)),
      }}));
    """)
    body = got["ok"]["body"]
    assert body["prices"] == {"VOD.L": 0.75, "IGLN.L": 75, "7203.T": 75}
    assert body["currencies"]["VOD.L"] == "GBP"
    assert body["history"]["VOD.L"]["closes"] == [0.5]
    assert body["history"]["7203.T"]["dates"] == ["2026-01-05"]      # 도쿄 기준 거래일
    assert body["missing"] == [] and "1800" in got["ok"]["cache"]
    assert got["down"]["body"]["missing"] == ["DOWN"] and got["down"]["cache"] == "s-maxage=30"
    assert got["many"]["body"]["missing"] == ["T40", "T41"]


@needs_node
def test_통화_추정이_파이썬과_JS_에서_같다(tmp_path):
    tickers = ["005930.KS", "7203.T", "0700.HK", "VOD.L", "600519.SS", "000001.SZ", "SHOP.TO", "AAPL"]
    got = run_node(tmp_path / "search.mjs", f"""
      const m = await import({json.dumps((ROOT / 'api/search.js').as_uri())});
      console.log(JSON.stringify({json.dumps(tickers)}.map(m.inferCurrency)));
    """)
    assert got == [holdings.infer_currency(t) for t in tickers]
    assert got[4:7] == ["CNY", "CNY", "CAD"]


@needs_node
@pytest.mark.parametrize("name", ["web/dashboard.html", "public/index.html"])
def test_화면의_추가매수와_상관_계산(tmp_path, name):
    page = (ROOT / name).read_text(encoding="utf-8")
    js = page[page.rindex("<script>") + len("<script>"):page.rindex("</script>")]
    js = js.replace("polling=setInterval(load,15000);", "")
    got = run_node(tmp_path / "page.js", """
      const el = new Proxy(function () {}, {get: (t, k) => k === Symbol.toPrimitive ? () => '' : el,
        set: () => true, apply: () => el});
      globalThis.window = {__REMOTE__: true};
      globalThis.document = {getElementById: () => el, querySelector: () => el,
        querySelectorAll: () => [], addEventListener() {}, createElement: () => el};
      const store = {};
      globalThis.localStorage = {getItem: k => store[k] ?? null, setItem(k, v) { store[k] = v; }};
      globalThis.fetch = async () => ({ok: false, status: 503, json: async () => ({})});
    """ + js + """
      ;(async () => {
        const out = {};
        // 휴장일이 다른 두 시장. 같은 날짜끼리는 완전히 같은 종가다.
        const day = i => new Date(Date.UTC(2026, 0, 1 + i)).toISOString().slice(0, 10);
        const px = i => 100 + 10 * Math.sin(i * 1.7) + i;
        const h = skip => { const ix = [...Array(80).keys()].filter(i => i % skip);
          return {dates: ix.map(day), closes: ix.map(px)}; };
        const row = (ticker, avg_cost) => ({ticker, quantity: 1, avg_cost, currency: 'KRW'});
        const d = analyzeClient([row('A', 40), row('B', 50)],
          {prices: {A: 1, B: 1}, history: {A: h(7), B: h(5)}}, {KRW: 1}).diagnostics;
        out.corr = d.correlation.avg_correlation;
        out.days = [d.correlation.window_days, d.volatility.window_days];

        await RemoteStore.add({ticker: 'X', quantity: 10, currency: 'USD'});
        out.lot = await RemoteStore.add({ticker: 'X', quantity: 5, mode: 'lot'}).catch(e => e.message);
        await RemoteStore.add({ticker: 'X', quantity: 5, avg_cost: 20, mode: 'lot'});
        out.row = RemoteStore._read()[0];

        const asked = [];
        globalThis.fetch = async url => { const s = decodeURIComponent(url.split('symbols=')[1]).split(',');
          asked.push(s.length); return {ok: true, json: async () => ({
            prices: Object.fromEntries(s.map(k => [k, 2])), history: {}})}; };
        RemoteStore._write([...Array(45).keys()].map(i => ({...row('T' + i, 1), currency: 'USD'})));
        await RemoteStore.analyze();
        out.asked = asked;
        out.unconverted = window.__lastAnalysis.valuation.unconverted;
        console.log(JSON.stringify(out));
      })();
    """)
    common = sum(1 for i in range(80) if i % 7 and i % 5) - 1
    assert got["corr"] == 1.0, "다른 날짜끼리 짝지었다"
    assert got["days"] == [common, common]
    assert "매수단가" in got["lot"]
    assert (got["row"]["quantity"], got["row"]["avg_cost"]) == (15, 20)
    assert got["asked"] == [40, 6] and got["unconverted"] == []


def test_공개_문구가_실제_전송과_맞는다():
    for name in ("web/dashboard.html", "public/index.html"):
        page = (ROOT / name).read_text(encoding="utf-8")
        assert "종목 코드는 서버로 전송됩니다" in page, name
        assert "서버로 전송되지 않" not in page, name
