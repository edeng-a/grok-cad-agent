# Security

This app runs Python that a language model wrote, on the machine that serves it. On your own
computer that is a convenience; on a server strangers can reach, it means **visitors choose code
that runs on your server** (a part description is enough to ask the model for it). This file
says what protects you, what does not, and how to put the app online.

## Layers

| layer | what it does | where |
|---|---|---|
| AST guard | imports only exactly `cadquery`, `math`, `numpy`; rejects `open`/`eval`/`exec`/`getattr`, dunders, `match`, strings containing `__`, exporters/importers, numpy file I/O | `cad_exec.static_guard` |
| child process | restricted builtins, the same import rule at runtime, helpers with empty globals, no API key or token in its environment | `cad_exec._CHILD_SOURCE` |
| limits | 90 s timeout; Linux/macOS memory, file-size and CPU caps; Windows Job Object (memory cap, no child processes, killed on timeout) | `cad_exec` |
| sandbox (opt-in, Linux) | `CAD_SANDBOX=unshare`: new user and network namespace per script: no network, cannot read other processes' memory or environment | `cad_exec.sandbox_status` |
| public mode | `CAD_PUBLIC=1`: BYOK only, refuses to start while the server holds any key, requires the sandbox, optional access code, rate limits | `public_mode.py`, `app.py` |
| app | listens on `localhost` only (`.streamlit/config.toml`); typed keys stay in the browser session, never on disk or in logs | `app.py` |

The AST guard and the child process are defence in depth, **not a sandbox**. A 2026-12 review
found three ways past them (`cadquery.cqgi`, `match` class patterns, `str.format` attribute
walks); all three are closed and are regression tests in `tests/test_cad_exec.py`. Assume more
exist, and let the sandbox and public mode limit what a script that gets out can reach.

## Putting it online

1. **Public mode.** In `.env`: `CAD_PUBLIC=1`, and remove `ANTHROPIC_API_KEY`, `XAI_API_KEY`,
   `.streamlit/secrets.toml` and any `ant auth login` profile from the server account. Public
   mode will not start otherwise: a key on disk is a file an escaped script could print, and a
   shared key is a bill anyone can run up. Visitors paste their own key.
2. **Sandbox.** Public mode sets `CAD_SANDBOX=unshare` and refuses to start if it does not work.
   It needs unprivileged user namespaces:
   - Ubuntu 24.04+ restricts them through AppArmor
     (`sysctl kernel.apparmor_restrict_unprivileged_userns`); allow them for this service, or
     run it in a VM.
   - Docker's default seccomp profile blocks them. Prefer a VM, or gVisor (`--runtime=runsc`),
     over loosening seccomp.
3. **A dedicated account or VM.** Run the app as a user that owns nothing else: no SSH keys,
   no cloud credentials, no other projects. A script that escapes the guard runs as that user
   and can still read what it can read (see *What is left*).
4. **HTTPS in front.** Keep Streamlit on `localhost` and put a reverse proxy (Caddy, nginx)
   with TLS in front of it: visitors type API keys into this page.
5. **Access code and limits.** `CAD_ACCESS_CODE` (shared code), `CAD_MAX_CONCURRENT` (default
   2 builds at once, each up to `CAD_MEMORY_MB`=4 GB), `CAD_SESSION_RUNS_PER_HOUR` (10),
   `CAD_RUNS_PER_HOUR` (60), `CAD_KEEP_OUTPUTS_MIN` (60). Size the server for
   `CAD_MAX_CONCURRENT × CAD_MEMORY_MB`.

## What is left

With all of the above, a script that escapes the guard still runs as the app's user, inside a
namespace with no network. It **can** read files that user can read (the app's source, other
visitors' generated parts from the last hour) and show them in its own error output, write
into other visitors' output folders, and use CPU and memory up to the limits. It **cannot**
reach the network, read the app process (where typed keys live), or find a key on disk.

Removing the rest needs a per-run filesystem: a throwaway container or microVM per build
(gVisor, Firecracker) with only the run folder mounted. That is the step before running this
for a large audience.

## Reporting

Open a GitHub issue without exploit details and ask for a private channel.

## 한국어 요약

외부에 공개하면 방문자가 서버에서 실행될 코드를 (모델을 통해) 고를 수 있습니다. 공개할 때는
`CAD_PUBLIC=1`을 켜세요. 그러면 서버에 API 키가 하나라도 있으면 시작하지 않고(방문자가 자기
키를 입력), 모든 스크립트를 네트워크가 없는 별도 네임스페이스(`unshare`)에서 실행하며, 접근
코드·동시 실행 수·시간당 실행 수 제한과 1시간 지난 결과 삭제를 적용합니다. 전용 계정이나 VM에서
돌리고, HTTPS 리버스 프록시 뒤에 두세요. 남는 위험: 가드를 우회한 스크립트는 그 계정이 읽을 수
있는 파일(앱 소스, 다른 방문자의 최근 결과)을 읽어 보여 줄 수 있습니다. 큰 규모로 공개하려면
실행마다 일회용 컨테이너(gVisor 등)가 필요합니다.
