# Heat Pump vs. Gas Furnace Calculator (미국 가정 난방비 비교 사이트)

미국 50개 주 + 워싱턴 DC의 **EIA 주택용 전기·가스 요금**과 **NOAA 난방도일(HDD)**을 자동으로 받아, 히트펌프와
가스보일러의 연간·10년 난방비, 손익분기 전기/가스 요금비, CO₂ 배출을 비교하는 정적 웹사이트입니다.
외부 프레임워크·유료 API 없이 **Python 표준 라이브러리만으로 빌드**되며, `dist/` 폴더를 그대로 올리면 배포됩니다.

- 배포 URL: `https://eugeneytkim-web.github.io/us-energy-calc/` (GitHub Pages · `.github/workflows/update-rates.yml`로 매월 자동 갱신·배포)
- `SITE_URL` 기본값도 위 주소이며, 다른 도메인을 쓰면 환경변수(또는 저장소 variable `SITE_URL`)만 바꿔 다시 빌드
- 데이터 최종 확인: **2026-12-23 (UTC)** · 전기 **2026년 10월**(EIA, 2026-12-22 발표) · 가스 **2025년 연평균**(EIA, 2026-11-30 발표) · HDD **1991–2020**(NOAA NCEI)
- 생성 페이지: **55개 HTML** (홈 1 + 주별 51 + 주별 목차 1 + 방법론 1 + 404 1), `sitemap.xml` URL 54개

---

## 1. 폴더 구조

```
us-energy-calc/
├── README.md                      ← 이 파일 (배포·운영 가이드)
├── data/
│   ├── state_rates.json           ← 계산기가 쓰는 최종 데이터 (51개 주+DC, 출처·기준연월·상수 포함)
│   ├── update_log.jsonl           ← 데이터가 바뀔 때마다 한 줄씩 쌓이는 갱신 로그 (방법론 페이지에 표시)
│   └── raw/                       ← 수집 원본 스냅샷 (EIA 표 HTML 2개, NOAA HDD JSON) — 검증·감사용
├── scripts/
│   ├── fetch_eia_rates.py         ← EIA·NOAA 데이터 수집 → data/state_rates.json
│   ├── calc.py                    ← 계산 엔진 (Python 기준 구현)
│   ├── build_site.py              ← 정적 사이트 생성 → dist/
│   ├── test_calc.py               ← 계산식·데이터 단위 테스트 (16개)
│   └── verify_site.py             ← Playwright 실제 렌더링·상호작용·스크린샷 검증 (40개 체크)
├── site_assets/                   ← 사이트 원본 자산 (CSS 1, JS 2)
│   ├── style.css
│   ├── calc-core.js               ← 브라우저용 계산 엔진 (calc.py와 동일한 식)
│   └── app.js                     ← 입력·결과·차트 UI
├── .github/workflows/update-rates.yml   ← 매월 자동 갱신 + GitHub Pages 배포 워크플로우
├── dist/                          ← 빌드 결과물 (이 폴더가 곧 배포 사이트)
└── verification_report.json       ← 마지막 검증 결과 기록
```

## 2. 지금 바로 로컬에서 확인하기

```bash
cd projects/us-energy-calc

# 1) 사이트 빌드 (data/state_rates.json → dist/)
python3 scripts/build_site.py

# 2) 브라우저로 보기 (로컬 서버; 확인 후 Ctrl+C로 종료)
python3 -m http.server 8000 --directory dist
#   → http://localhost:8000/index.html

# 3) 계산식 단위 테스트
python3 scripts/test_calc.py

# 4) 실제 브라우저 렌더링 검증 + 스크린샷 (최초 1회: pip install playwright && python3 -m playwright install chromium)
python3 scripts/verify_site.py
```

`verify_site.py`는 내부적으로 임시 로컬 서버를 띄웠다가 **검증이 끝나면 반드시 종료**하고,
콘솔 에러 0건·모바일(390px)/데스크톱(1366px) 레이아웃·JS↔Python 계산 일치를 확인한 뒤
`downloads/us-energy-calc-preview-*.png` 스크린샷을 저장합니다.

> 이 작업 환경(샌드박스)에는 Chromium 시스템 라이브러리가 `/workspace/tmp/libs/root/usr/lib/x86_64-linux-gnu`에
> 풀려 있어, 여기서 다시 검증할 때는 `LD_LIBRARY_PATH=/workspace/tmp/libs/root/usr/lib/x86_64-linux-gnu TMPDIR=/workspace/tmp/pw python3 scripts/verify_site.py`로 실행합니다.
> 일반 PC에서는 `pip install playwright && python3 -m playwright install --with-deps chromium`만 하면 됩니다.

### 데이터 새로 받기

```bash
# API 키 없이: EIA 공개 표(HTML) + NOAA NCEI에서 실측 최신값 수집 (현재 이 방식으로 받음)
python3 scripts/fetch_eia_rates.py --force-public

# EIA API 키가 있으면 자동으로 EIA Open Data API v2 사용
EIA_API_KEY=your_key python3 scripts/fetch_eia_rates.py
```

- 수집 후 자동 검증합니다: 51개 지역 모두 존재, 전기 5~90¢/kWh, 가스 $3~90/Mcf, HDD 0~12,000 범위 밖이면 **저장하지 않고 중단**.
- 데이터가 실제로 바뀐 경우에만 `data/update_log.jsonl`에 기록이 추가됩니다.

## 3. 데이터 출처 (실측 vs 가공 구분)

| 항목 | 실제 출처 | 기준 | 비고 |
|---|---|---|---|
| 주택용 전기요금 (¢/kWh) | **EIA Electric Power Monthly, Table 5.6.A** (HTML 표 실측 수집) | **2026년 10월** (2026-12-22 발표) | 2025년 10월 값도 함께 저장(전년 대비 표시용). 잠정치라 추후 수정 가능 |
| 주택용 가스요금 ($/Mcf) | **EIA Natural Gas Prices – Average Residential Price by State, Annual** (HTML 표 실측 수집) | **2025년 연평균** (2026-11-30 발표) | `$/therm = $/Mcf ÷ 10.37`로 환산. 10.37은 EIA 공식 FAQ의 2025년 평균 열량 1,037 Btu/cf 기준 |
| 난방도일 HDD (base 65°F) | **NOAA NCEI Climate at a Glance** statewide HDD, 1991–2020 평년값 (JSON 실측 수집) | **1991–2020** | 본토 48개 주. DC·AK·HI는 같은 기관의 1991–2020 U.S. Climate Normals 대표 관측소 값(Reagan National 4,030 / Anchorage 10,194 / Lihue 1) |
| 전기 CO₂ 배출계수 | EIA U.S. Electricity Profile 2024: 785 lb/MWh | 2024 | 0.785 lb/kWh = 0.3561 kg/kWh (전국 평균) |
| 천연가스 CO₂ 배출계수 | U.S. EPA GHG Emission Factors Hub (2025) Table 1: 53.06 kg CO₂/MMBtu | 2025 | = 5.306 kg/therm |

**가공·추정한 부분(데이터가 아니라 계산 가정)** — 모두 방법론 페이지에 공개:
- 주택 열손실 계수 UA: 0.20 / 0.28 / 0.40 Btu/(h·°F·sq ft) (잘 단열 / 평균 / 노후) — 계획용 기본값, 사용자가 연간 부하(MMBtu) 직접 입력 가능
- 기본 장비: 히트펌프 HSPF2 8.5(한랭지 9.5), 가스보일러 AFUE 80%(고효율 95%)
- 10년 누적은 물가상승·할인 없는 단순 합산. 설치비·유지비·리베이트 미포함(선택 입력 시 단순 회수기간만 계산)

## 4. 무료 배포 방법

### 방법 A — Cloudflare Pages (추천, 도메인 없이도 `*.pages.dev` 무료 HTTPS)

**A-1. GitHub 저장소 연결 (자동 갱신까지 한 번에)**
1. GitHub에서 새 저장소를 만듭니다(이름 예: `us-energy-calc`).
2. 이 폴더에서:
   ```bash
   git init && git add . && git commit -m "Initial site"
   git branch -M main
   git remote add origin https://github.com/<본인계정>/us-energy-calc.git
   git push -u origin main
   ```
3. Cloudflare 대시보드 → **Workers & Pages → Create → Pages → Connect to Git** → 저장소 선택.
4. 빌드 설정:
   - Framework preset: **None**
   - Build command: `python3 scripts/build_site.py`  (저장소에 최신 `data/`·`dist/`가 커밋되어 있어 네트워크 없이 빌드됨)
   - Build output directory: `dist`
   - 환경변수(선택): `SITE_URL` = `https://<프로젝트명>.pages.dev` (또는 보유 도메인)
5. **Save and Deploy** → 1~2분 뒤 `https://<프로젝트명>.pages.dev` 공개.

**A-2. 빌드 없이 폴더 통째로 업로드 (가장 빠른 테스트)**
- Cloudflare 대시보드 → Workers & Pages → Create → Pages → **Direct Upload** → `dist` 폴더를 zip으로 올립니다.

### 방법 B — GitHub Pages (저장소만으로 무료 호스팅 · 현재 적용된 방식)
1. 저장소 **Settings → Pages → Build and deployment → Source: GitHub Actions** 로 설정.
2. `SITE_URL` 기본값이 `https://eugeneytkim-web.github.io/us-energy-calc`로 들어 있어 별도 설정 없이 동작합니다. 보유 도메인으로 바꿀 때만 **Settings → Secrets and variables → Actions → Variables**에 `SITE_URL`을 추가하세요.
3. 포함된 워크플로우(`.github/workflows/update-rates.yml`)가 매월 1일 06:00 UTC에 자동 갱신·배포하며, **Actions → Update EIA/NOAA rates and rebuild site → Run workflow**로 수동 실행도 가능합니다.
4. 모든 내부 링크가 상대경로라 하위 경로(`/us-energy-calc/`)에서도 그대로 동작합니다.

> `SITE_URL`을 바꾼 뒤에는 로컬에서 `SITE_URL=https://내도메인 python3 scripts/build_site.py`로 한 번 다시 빌드해야
> canonical·sitemap URL이 새 주소로 바뀝니다(워크플로우가 돌 때 자동 반영).

## 5. `EIA_API_KEY` 무료 발급 (선택이지만 권장)

1. https://www.eia.gov/opendata/register.php 에서 이메일로 무료 가입 → API 키가 메일로 옵니다.
2. GitHub 저장소 → **Settings → Secrets and variables → Actions → Secrets → New repository secret**
   이름 `EIA_API_KEY`, 값에 키 입력.
3. 워크플로우가 자동으로 `fetch_eia_rates.py`에 키를 넘기고, 스크립트는 **EIA Open Data API v2**
   (`electricity/retail-sales`, `natural-gas/pri/sum`)로 전환합니다. API 호출이 실패하면 공개 HTML 표로 자동 폴백합니다.
4. 로컬 테스트: `EIA_API_KEY=... python3 scripts/fetch_eia_rates.py`

## 6. 도메인 연결

1. (보유 도메인이 없다면) Cloudflare Registrar·Namecheap 등에서 도메인 구입(연 $10 내외). 없어도 `*.pages.dev`로 운영 가능.
2. Cloudflare Pages 프로젝트 → **Custom domains → Set up a custom domain** → 도메인 입력 → 화면 안내대로 DNS 레코드(CNAME) 추가.
3. HTTPS 인증서는 자동 발급됩니다. 이후 `SITE_URL`을 새 도메인으로 바꿔 빌드·재배포하세요.

## 7. Google Search Console 등록

1. https://search.google.com/search-console → **URL prefix**에 사이트 주소 입력 → 소유 확인
   (HTML 태그 방식이면 `scripts/build_site.py`의 `page_head()`에 태그를 추가하거나, DNS TXT 레코드 방식 권장).
2. 등록 후 **Sitemaps**에 `sitemap.xml` 입력 → 제출. (54개 URL)
3. 초기 색인 확인은 1~2주 걸릴 수 있습니다. 홈·주별 페이지 모두 고유한 `title`, `description`, `canonical`, JSON-LD를 갖고 있습니다.

## 8. 수익화 연결 (현재는 자리표시자만 있음)

- **리드젠/제휴 CTA 자리**: `scripts/build_site.py`의 `cta_placeholder()` 함수입니다. 현재는 "Placeholder · not active"로
  표시되며 아무 링크도 없습니다. 제휴 파트너(예: 설치 견적 마켓플레이스)가 정해지면 이 함수의 내용을 실제 링크·신청 폼으로
  바꾸고, **제휴 표시 문구(disclosure)**를 함께 넣으세요. 후기·수치를 지어내지 않습니다.
- **AdSense**: 승인 후 받은 스크립트를 `page_head()`(또는 `<head>` 직후)와 광고 슬롯 위치에 넣고 다시 빌드하면
  모든 페이지에 반영됩니다. 개인정보처리방침·쿠키 고지 페이지를 함께 만드는 것이 좋습니다(AdSense 정책).
- 광고를 붙여도 계산기 결과 영역과 면책 문구를 가리지 않도록 배치를 유지하세요.

## 9. 자동 갱신 워크플로우

`.github/workflows/update-rates.yml`
- **언제**: 매월 1일 06:00 UTC (한국시간 15:00) + Actions 탭에서 수동 실행(`workflow_dispatch`)
- **무엇을**: `fetch_eia_rates.py` → `test_calc.py` → `build_site.py` → `data/`·`dist/`에 변경이 있을 때만 커밋·푸시 → GitHub Pages 배포
- EIA는 전월 데이터를 다음 달 말경 발표하므로, 한 달에 한 번 돌면 새 발표를 빠짐없이 집어갑니다. 급하게 최신값이 필요하면 수동 실행.
- 변경된 데이터는 방법론 페이지 하단 **Update log** 표에 자동으로 쌓입니다.

## 10. 검증 결과 요약 (2026-12-23)

- `build_site.py`: **55개 HTML 페이지** 생성 성공 (주별 51 + 홈 + 주별 목차 + 방법론 + 404), `sitemap.xml` URL 54개
- `test_calc.py`: **16개 테스트 통과** — 극단값(싼/비싼 전기, AFUE 80 vs 95, HSPF2 8.5 vs 9.5, 한랭지 ME vs 온난 FL),
  손익분기 비율 = HSPF2÷AFUE 수식 일치, 95% 보일러가 80%보다 가스 덜 씀, 한랭지 부하 > 온난지 부하 등 물리적 타당성 확인
- `verify_site.py`: **40개 체크 전부 통과**
  - 브라우저 콘솔/페이지 에러 0건 (데스크톱 1366px · 모바일 390px)
  - 가로 오버플로 0px, 모바일에서 계산기 세로 스택·헤더 한 줄·넓은 표는 내부 스크롤
  - 브라우저 JS 계산값 ↔ Python `calc.py` 계산값 3개 시나리오 **오차 0.00e+00** (동일 부동소수점)
  - Maine(가스보일러 우세: 연 $2,427 vs 히트펌프 $3,734) · Texas(히트펌프 우세: 연 $465 vs $577) 페이지 프리셋·결과 일치
  - 상태 전환(TX), 프리셋 선택, 직접 부하 입력, 설치비 차액 입력 시 회수기간 카드 표시, 내부 링크 전부 해결
- 스크린샷 (`downloads/`):
  - `us-energy-calc-preview-home-desktop.png`
  - `us-energy-calc-preview-maine-desktop.png`
  - `us-energy-calc-preview-texas-desktop.png`
  - `us-energy-calc-preview-home-mobile.png`, `us-energy-calc-preview-home-mobile-results.png`
  - `us-energy-calc-preview-maine-mobile.png`

## 11. 알려진 한계

- **난방 전용 비교**입니다. 히트펌프의 냉방 대체 효과(여름철 에어컨 절감)는 계산에 넣지 않았습니다.
- 프로판·등유·전기저항·지열은 이번 버전에서 비교 대상이 아닙니다.
- 주 평균 요금은 계시별(TOU)·소비 구간별·고정요금을 반영하지 않습니다. 실제 고지서 금액과 다를 수 있습니다.
- HSPF2는 DOE 표준 시험값이라 실제 계절 효율은 주택·설치·냉방/난방 부하비에 따라 달라집니다(보조 저항 히트 비율을 직접 넣어 보정 가능).
- EIA 월별 요금은 잠정치로 추후 수정됩니다. 월간 워크플로우가 다음 달에 다시 받아 반영합니다.
- 계산 결과는 **교육·추정용**이며 시공 견적이 아닙니다. 모든 페이지에 면책 문구가 있습니다.
