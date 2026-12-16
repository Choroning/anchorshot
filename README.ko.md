# [2026학년도 가을학기] 앵커샷 (AnchorShot)

![Last Commit](https://img.shields.io/github/last-commit/Choroning/anchorshot)
![Languages](https://img.shields.io/github/languages/top/Choroning/anchorshot)

![합성 제보 사진을 위험으로 판정한 앵커샷 데스크](docs/images/desk_demo.jpg)

이 레포지토리는 소프트웨어공학 과목의 팀 단위 텀 프로젝트인 앵커샷의 소스 코드를 담고 있습니다.

*작성자: 21팀, A를 가져가 (심병수, 박철원)*
<br><br>

## 📑 목차

- [레포지토리 소개](#about-this-repository)
- [강의 정보](#course-information)
- [사전 요구사항](#prerequisites)
- [실행 방법](#getting-started)
- [선택 기능](#optional-features)
- [레포지토리 구조](#repository-structure)
- [라이선스](#license)

---


<br><a name="about-this-repository"></a>
## 📝 레포지토리 소개

- 앵커샷은 언론사 제보 데스크가 시민 제보 사진을 링크로 받고, 사진마다 점수와 근거, 데스크의 다음 행동을 확인하는 웹 서비스입니다.
- `anchorshot3/`에는 접수 기록, 손실 등급, 결정 근거, 정황 근거, 점수와 판정의 다섯 단계로 사진을 판정하는 엔진이 있습니다.
- `app/`과 `web/`에는 제보 링크, 데스크, 원본 요청, 공개 검증, 해시 체인 기록을 제공하는 FastAPI 웹 앱이 있습니다.
- 판정 규칙의 설계와 실제 사진으로 측정한 정확도는 `docs/`에 정리했습니다.

> **🤖 생성형 AI 도구 사용**
> 이 과목은 생성형 AI 도구 사용을 권장하며, 이 레포지토리는 코드 구현과 문서화에 [Claude Code](https://claude.ai/download)와 [Codex](https://github.com/openai/codex)를 사용합니다.

<br><a name="course-information"></a>
## 📚 강의 정보

- **학기:** 2026학년도 가을학기 (9월 - 12월)
- **소속:** 고려대학교(서울)

|학수번호      |강의명    |이수구분|교수자|개설학과|
|:----------:|:-------|:----:|:------:|:----------------|
|`COSE352-01`|소프트웨어공학|전공필수|인호 교수|컴퓨터학과|

### 과목 개요

스타트업을 위한 린 소프트웨어공학을 지향하는 과목으로, 린 스타트업, 비즈니스 모델, 애자일 프로세스, AI 기반 소프트웨어공학을 다루며 팀 단위 텀 프로젝트를 수행합니다. 앵커샷은 이 텀 프로젝트로 만든 서비스이며, 만든 팀은 21팀, A를 가져가 입니다.

<br><a name="prerequisites"></a>
## ✅ 사전 요구사항

- Python 3.12
- 외부 확인 기능에 쓰는 서비스별 API 키(선택)

- **💻 개발 환경**

| 도구 | 회사 |  운영체제  | 비고 |
|:-----|:-------:|:----:|:------|
|Python 3.12|Python Software Foundation|Windows, macOS|FastAPI, Uvicorn|

<br><a name="getting-started"></a>
## 🚀 실행 방법

레포지토리 루트에서 가상 환경을 만들고 의존성을 설치합니다.

```bash
python3.12 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

데스크 암호와 링크 주소를 환경 변수로 정한 뒤 서버를 실행합니다. 데스크는 `http://127.0.0.1:3014/desk`에서 열립니다.

```bash
export ANCHORSHOT_DESK_PASSCODE=<데스크 암호>
export ANCHORSHOT_BASE_URL=http://127.0.0.1:3014
python -m uvicorn app.main:app --host 127.0.0.1 --port 3014
```

`scripts/demo_load.py`는 실행 중인 서버에 사건 링크 하나와 시연 제보 6건을 넣습니다. 카메라 원본 두 장, AI 생성 이미지, 메타데이터를 지운 AI 이미지를 차례로 넘기며, 기본 데스크 암호로 로그인하므로 `ANCHORSHOT_DESK_PASSCODE`를 정하지 않은 서버에서 실행합니다.

```bash
python scripts/demo_load.py http://127.0.0.1:3014 원본A.jpg 원본B.jpg AI이미지.jpg 메타제거AI.png
python -m pytest -q tests tests_app
```

웹 앱 없이 사진을 판정하거나 예전 사진을 보관소에 넣을 때는 명령줄 도구를 씁니다.

```bash
python -m anchorshot3 analyze 사진.jpg --archive archive_data --via kakao --event-time 2026-12-07T08:30:00+09:00
python -m anchorshot3 add 예전사진.jpg --archive archive_data --kind external --first-seen 2025-01-01T00:00:00+09:00 --fingerprint-only
```

<br><a name="optional-features"></a>
## ⚙️ 선택 기능

외부 서비스를 쓰는 확인은 아래 환경 변수를 정했을 때만 동작하며, 이때 사진이 해당 서비스로 전송됩니다.

| 기능 | 켜는 방법 |
|:-----|:-----|
| OpenAI 출처 확인(SynthID, C2PA) | `OPENAI_API_KEY` |
| AI 생성과 얼굴 합성 탐지(Sightengine) | `SIGHTENGINE_API_USER`, `SIGHTENGINE_API_SECRET` |
| 역이미지 검색과 합성 원재료 후보(Google Cloud Vision) | `GOOGLE_VISION_API_KEY` |
| 지워진 C2PA 기록 되찾기(Adobe soft binding) | `CAI_SOFTBINDING_API_KEY` |
| TrustMark 워터마크 판독 | `pip install trustmark` |
| 현장 날씨(Open-Meteo) | 기본으로 켜짐(좌표는 소수 첫째 자리까지만 전송), `ANCHORSHOT_WEATHER=0`으로 끔 |
| OpenTimestamps 기록 | 기본으로 켜짐, `ANCHORSHOT_OTS=0`으로 끔 |

<br><a name="repository-structure"></a>
## 🗂 레포지토리 구조

```plaintext
anchorshot
├── anchorshot3         Five-stage verdict engine and command line tool
├── app                 FastAPI web app (tip links, desk, original requests, public verification, ledger)
├── web                 Pages and static files of the web app
├── docs                Design, accuracy measurements, a sample report, and README images
├── scripts             Demo data loader and evaluation scripts
├── tests               Engine tests
├── tests_app           Web app tests
├── Dockerfile          Container image definition
├── requirements.txt    Python dependencies
├── run_local.py        Local server launcher for the development machine
├── LICENSE             Documentation license (CC BY-NC-SA 4.0)
├── LICENSE-CODE        Code license (PolyForm Noncommercial 1.0.0)
├── README.ko.md
└── README.md
```

<br><a name="license"></a>
## 🤝 라이선스

이 레포지토리의 문서(README와 `docs/`의 문서)는 [CC BY-NC-SA 4.0](LICENSE), 코드는 [PolyForm Noncommercial 1.0.0](LICENSE-CODE)에 따라 배포됩니다. `web/static/img/`와 README 스크린샷에 들어 있는 보도 사진과 위키미디어 공용 사진(출처는 소개 페이지와 `web/static/credits.html`에 표기), `trust/` 폴더의 C2PA 신뢰 목록은 원저작자에게 권리가 있으며 이 라이선스의 대상이 아닙니다.
