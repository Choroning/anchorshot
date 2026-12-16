# [Fall 2026] AnchorShot

![Last Commit](https://img.shields.io/github/last-commit/Choroning/anchorshot)
![Languages](https://img.shields.io/github/languages/top/Choroning/anchorshot)

![The AnchorShot desk rating a composite tip photo as dangerous](docs/images/desk_demo.jpg)

This repository contains the source code of AnchorShot, a team-based term project for the Software Engineering course.

*Author: Team 21, A를 가져가 (심병수, 박철원)*
<br><br>

## 📑 Table of Contents

- [About This Repository](#about-this-repository)
- [Course Information](#course-information)
- [Prerequisites](#prerequisites)
- [Getting Started](#getting-started)
- [Optional Features](#optional-features)
- [Repository Structure](#repository-structure)
- [License](#license)

---


<br><a name="about-this-repository"></a>
## 📝 About This Repository

- AnchorShot is a web service with which a newsroom tip desk receives citizen photos through a link and sees a score, the evidence, and the desk's next action for each photo.
- `anchorshot3/` holds the engine that grades a photo in five stages: intake record, loss grade, decisive evidence, contextual evidence, and score with verdict.
- `app/` and `web/` hold the FastAPI web app that provides tip links, the desk, original requests, public verification, and the hash chain ledger.
- `docs/` describes the design of the verdict rules and the accuracy measured on real photos (in Korean).

> **🤖 Use of Generative AI Tools**
> This course encourages the use of generative AI tools; this repository uses [Claude Code](https://claude.ai/download) and [Codex](https://github.com/openai/codex) for code implementation and documentation.

<br><a name="course-information"></a>
## 📚 Course Information

- **Semester:** Fall 2026 (September - December)
- **Affiliation:** Korea University Seoul

| Course&nbsp;Code| Course            | Type          | Instructor      | Department                              |
|:----------:|:------------------|:-------------:|:---------------:|:----------------------------------------|
|`COSE352-01`|SOFTWARE ENGINEERING|Major Required|Prof. Hoh&nbsp;In|Department of Computer Science and Engineering|

### Course Overview

A course oriented toward lean software engineering for startups that covers lean startup, business models, agile processes, and AI-based software engineering, with a team term project. AnchorShot is the service built for this term project by Team 21, A를 가져가.

<br><a name="prerequisites"></a>
## ✅ Prerequisites

- Python 3.12
- API keys for the external checks (optional)

- **💻 Development Environment**

| Tool | Company |  OS  | Notes |
|:-----|:-------:|:----:|:------|
|Python 3.12|Python Software Foundation|Windows, macOS|FastAPI, Uvicorn|

<br><a name="getting-started"></a>
## 🚀 Getting Started

Create a virtual environment in the repository root and install the dependencies.

```bash
python3.12 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Set the desk passcode and the link address as environment variables, then start the server. The desk opens at `http://127.0.0.1:3014/desk`.

```bash
export ANCHORSHOT_DESK_PASSCODE=<desk passcode>
export ANCHORSHOT_BASE_URL=http://127.0.0.1:3014
python -m uvicorn app.main:app --host 127.0.0.1 --port 3014
```

`scripts/demo_load.py` adds one event link and six demo tips to a running server. It takes two camera originals, an AI-generated image, and an AI image with its metadata removed, in that order, and logs in with the default desk passcode, so run it against a server started without `ANCHORSHOT_DESK_PASSCODE`.

```bash
python scripts/demo_load.py http://127.0.0.1:3014 originalA.jpg originalB.jpg ai_image.jpg ai_no_metadata.png
python -m pytest -q tests tests_app
```

To grade a photo without the web app, or to add an older photo to the archive, use the command line tool.

```bash
python -m anchorshot3 analyze photo.jpg --archive archive_data --via kakao --event-time 2026-12-07T08:30:00+09:00
python -m anchorshot3 add old_photo.jpg --archive archive_data --kind external --first-seen 2025-01-01T00:00:00+09:00 --fingerprint-only
```

<br><a name="optional-features"></a>
## ⚙️ Optional Features

Checks that use an external service run only when the environment variables below are set, and the photo is then sent to that service.

| Feature | How to enable |
|:-----|:-----|
| OpenAI provenance check (SynthID, C2PA) | `OPENAI_API_KEY` |
| AI generation and face swap detection (Sightengine) | `SIGHTENGINE_API_USER`, `SIGHTENGINE_API_SECRET` |
| Reverse image search and composite source candidates (Google Cloud Vision) | `GOOGLE_VISION_API_KEY` |
| Recovery of stripped C2PA records (Adobe soft binding) | `CAI_SOFTBINDING_API_KEY` |
| TrustMark watermark reading | `pip install trustmark` |
| On-site weather (Open-Meteo) | On by default (coordinates sent to one decimal place), off with `ANCHORSHOT_WEATHER=0` |
| OpenTimestamps records | On by default, off with `ANCHORSHOT_OTS=0` |

<br><a name="repository-structure"></a>
## 🗂 Repository Structure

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
## 🤝 License

The documents in this repository (the READMEs and the documents in `docs/`) are licensed under [CC BY-NC-SA 4.0](LICENSE), and the code under [PolyForm Noncommercial 1.0.0](LICENSE-CODE). The news photos and Wikimedia Commons photos in `web/static/img/` and in the README screenshot, whose sources are given on the landing page and in `web/static/credits.html`, and the C2PA trust lists in the `trust/` folders belong to their original authors and are not covered by these licenses.
