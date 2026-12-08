# 앵커샷 v3

Cycle 1–3 앵커샷 웹 앱(제보 링크·데스크·원본 요청·공개 검증·해시 체인)에 v3 분석 판정 엔진을 얹은 판이다. 가짜를 쫓지 않고 받는 순간 원본과 기록을 붙잡는다. 점수(0–100)와 근거는 "보도해도 되나, 다음에 무엇을 하나"를 데스크에 알려 주는 데 쓴다. 설계는 `docs/DESIGN.md`, 구현 상태는 그 문서 5절이다.

## 폴더

| 경로 | 내용 |
|---|---|
| `app/`, `web/` | 웹 앱(옛 앵커샷에서 가져옴). 판정·점수는 `app/service.py`가 `anchorshot3`에 맡긴다 |
| `anchorshot3/` | 판정 엔진(S0 접수 기록 → S1 손실 → S2 출처·보관소·역검색 → S3 메타데이터·탐지기 → S5 점수·판정) |
| `tests/` | 엔진 시험 44개 |
| `tests_app/` | 웹 앱 시험 75개(옛 앵커샷 시험 + 가벼운·깊은 확인과 속보·정밀 기준) |
| `scripts/demo_load.py` | 실행 중인 서버에 시연 제보 6건 넣기 |
| `scripts/evaluate_samples.py`, `scripts/scenario_real.py` | 실제 사진 판정표, 보관소 시나리오 |
| `scripts/accuracy_eval.py` | 17쪽판 시험 세트로 옛 포렌식과 v3 정확도 비교(`docs/accuracy.md`) |
| `docs/` | 설계, 정확도 측정, 실제 사진 판정표, 한 장 보고서 예시 |
| `run_local.py` | 로컬 서버 실행(등록 포트 3014, 127.0.0.1) |

## 앱에서 바뀐 것과 그대로인 것

- 그대로: 제보 링크·QR, 앱 없는 업로드·촬영, 접수증, 해시 체인·OpenTimestamps, 데스크(실시간 목록, 원본 요청, 현장 추가 촬영 요청, 보도 후보, 위험 표시), 공개 검증·배지, C2PA 판독, 보안 장치.
- 바뀜: 판정과 점수는 v3 엔진이 낸다. 데스크는 판정·점수·점수 근거 표·다음 행동을 보여 주고, 옛 9개 항목은 "확인 항목(참고)"으로 남긴다.
	- 버튼이 쓰는 내부 판정 코드: 위험 → danger, 원본 확인 → verified, 나머지(위험 의심·확인 필요·신뢰 가능) → review
- 더함: 접수는 가벼운 확인(로컬 약 1.3초 + 무료인 OpenAI SynthID·C2PA 확인)만 하고, 비용 드는 외부 API는 깊은 확인에서 부른다. 사건 링크마다 속보·정밀 보도 기준을 고르고, 데스크에 "확인 단계" 칸과 "깊은 확인" 버튼이 생겼다(docs/DESIGN.md 2-1-1).
- 더함: 데스크에 "촬영 기기"(사진 기록의 기종과 제보한 기기·처음 사진의 기종 대조)와 "현장 정보"(태양 방향·높이, 그 지역 날씨. 점수에 넣지 않음) 칸이 생겼다.
- 더함: 모든 제보는 v3 보관소(`data/v3_archive`)에 지문·특징으로 쌓이고, 데스크의 "위험 표시"는 보관소에 가짜로도 등록한다.

## 환경

가상환경은 vault 밖 `Desktop\Academia\_Bench\COSE352_anchorshot_v3\.venv`(Python 3.12)다.

```
pillow==13.0.0 pillow-heif==1.8.1 imagehash==4.3.2 piexif==1.1.3 numpy opencv-python-headless
c2pa-python==0.38.0 httpx pytest invisible-watermark==0.2.0
fastapi==0.162.0 uvicorn[standard]==0.54.0 python-multipart qrcode cryptography
playwright(화면 확인용, 설치된 Chrome 사용)
```

## 실행

이 폴더에서 실행한다. `PY`는 위 가상환경의 python.exe다.

```
PY run_local.py --host 127.0.0.1 --background     # http://127.0.0.1:3014 , 데스크 암호 21jo
PY scripts/demo_load.py http://127.0.0.1:3014 갤럭시원본A.jpg 사진B.jpg AI이미지.jpg 메타제거AI.png
PY run_local.py --stop
PY -m pytest -q tests && PY -m pytest -q tests_app
```

포트 3014는 `Admin\port-management\ports.json`에 `anchorshot-v3`로 등록돼 있다.

명령줄로 판정만 할 때:

```
PY -m anchorshot3 analyze 사진.jpg --archive archive_data --via kakao --event-time 2026-12-07T08:30:00+09:00
PY -m anchorshot3 add 예전사진.jpg --archive archive_data --kind external --first-seen 2025-01-01T00:00:00+09:00 --fingerprint-only
```

## 선택 기능 켜기

| 기능 | 켜는 법 |
|---|---|
| SynthID·OpenAI C2PA 확인 | `OPENAI_API_KEY` 환경 변수(사진이 OpenAI로 전송됨) |
| 역이미지 검색 | `GOOGLE_VISION_API_KEY` 환경 변수(Web Detection, 월 1,000건 무료) |
| TrustMark | `pip install trustmark` |
| 지워진 C2PA 되찾기(Adobe soft binding 조회) | `CAI_SOFTBINDING_API_KEY` 환경 변수(Adobe/CAI 담당자에게 받는 키, 사진이 Adobe로 전송됨). 사진(지문 조회용)을 보내고, TrustMark 워터마크가 읽히면 그 값도 함께 보냄 |
| 현장 날씨 | 키 없이 기본으로 켜짐(Open-Meteo, 0.1° 좌표만 전송). 끄려면 `ANCHORSHOT_WEATHER=0` |
| AI 생성·얼굴 합성 탐지 | `SIGHTENGINE_API_USER`·`SIGHTENGINE_API_SECRET` 환경 변수(사진이 Sightengine으로 전송됨, 한 번 호출로 genai·deepfake 두 모델. 무료 월 2,000 operations) |
| 합성 원재료 후보 | 역이미지 검색 키가 있으면 함께 동작(사진 일부만 일치하는 페이지를 참고로 표시) |
