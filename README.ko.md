# Session Handoff (`v0.2.2`)

<p align="center">
  <a href="./README.md">English</a> ·
  <a href="./README.zh-CN.md">简体中文</a> ·
  <a href="./README.zh-TW.md">繁體中文</a> ·
  <a href="./README.ja.md">日本語</a> ·
  <strong>한국어</strong>
</p>

> 긴 다세대 AI 대화를 간결하고 충돌 없는 `HANDOFF.md`(`<= 15 KB`)로 증류하고, fail-closed 원본 백업 후 새로운 후속 세션으로 안전하게 전환합니다. **Antigravity** 및 **DeepSeek Harness (`dsh`)** 환경을 별도 설정 없이 바로 지원합니다.

---

## 핵심 기능

- **제로 설정 듀얼 증류 엔진**:
  - **⚡ Antigravity 기본 할당량 (`provider = "antigravity"`, 기본값)**: 공식 `agy` CLI에 UTF-8 `stdin` 파이프로 전달하여 Windows 32 KB `argv` 제한을 회피합니다. 정제 텍스트 `<= 240,000`자는 단일 패스로 전역 중재하며 초대형 코퍼스는 `~120,000`자 단위로 자동 분할합니다. 외부 API 키가 필요 없습니다.
  - **🔑 외부 OpenAI-Compatible / DeepSeek API (`provider = "external"`)**: 호스트 할당량 소모 없이 34 KB 병렬 Map 청크 + 추론 모델 전역 Later-Wins 충돌 중재(폴백 포함)를 수행합니다.
- **시각적 MCP App 설정 패널 (`/handoff config`)**: `ui://session-handoff/settings.html`에서 원클릭으로 엔진과 모델을 전환합니다. API 키는 `APP_ONLY` 도구로 `${PLUGIN_DATA}/credentials.json`(`0600`)에 직접 저장되며 모델 대화 컨텍스트에 노출되지 않습니다.
- **4단계 Route B 파이프라인 + 4중 삭제 안전 잠금**: 노이즈 제거, 원자적 사실 원장, 꼬리 무손실 통과 구간, 코드 수준 출처 검증 및 UTF-8 바이트 상한 가드(기본 `<= 15,360` bytes).

---

## `v0.2.2` 주요 업데이트

1. **명시적 핀 이전 (`--transfer-pin`)**:
   - 기본적으로 안전 잠금 ③(`pinned`/`starred` 보호)을 엄격히 유지합니다.
   - `--spawn-next --transfer-pin`을 함께 명시한 경우에만 Python `ConversationClient`(네이티브 UTF-8 JSON)로 새 세션을 먼저 고정(다국어 제목 유지)합니다. 고정 실패 시 fail-closed로 즉시 중단하며 `starred: true` 세션은 절대 해제하거나 삭제하지 않습니다.
   - **Windows PowerShell 5.1 주의**: PowerShell 5.1에서 CJK 문자열이 포함된 `-Body`를 `Invoke-RestMethod`로 `UpdateConversation`에 직접 전송하지 마세요(기본 인코딩 때문에 제목이 `????`로 깨집니다). 항상 `session-handoff run --transfer-pin`을 사용하세요.
2. **600초 MCP 타임아웃 (`timeoutSeconds: 600`)**: `mcp_config.json`에 600초 타임아웃을 설정해 900 KB+ 다세대 증류 중 조기 타임아웃을 방지합니다.
3. **통계 파일 `*_stats.json` 자동 저장**: `handoff_prepare` 및 `lifecycle.py` 실행 시 `*_stats.json`(`elapsedSec`, `apiCalls`, `promptTokens`, `completionTokens`, `provider`, `inputBytes`, `outputBytes`)을 자동 기록합니다.
4. **모노레포 양단 지원 (`packages/dsh-session-handoff`)**: 순수 TypeScript 기반 DeepSeek Harness (`dsh`) / Cordis 어댑터 패키지를 함께 제공합니다.

---

## 빠른 시작

```bash
# MCP stdio 서버 실행
uv run --project . session-handoff mcp

# 오프라인 파일 증류 (시간순: 오래된 파일 -> 최신 파일)
uv run --project . session-handoff distill \
  --inputs session1.md session2.md \
  --output HANDOFF.md \
  --provider antigravity \
  --max-bytes 15360 \
  --stats-json HANDOFF_stats.json

# 전체 수명주기 전환 (dry-run 사전 점검)
uv run --project . session-handoff run \
  --conv-ids id1,id2 \
  --spawn-next \
  --next-title "3세대 후속 세션 · 아키텍처 정리" \
  --transfer-pin \
  --cleanup delete \
  --dry-run
```

---

## 벤치마크 및 검증

- 익명화 벤치마크 및 합성 충돌 반전 자가 테스트: [docs/BENCHMARK.md](./docs/BENCHMARK.md)
- DeepSeek Harness (`dsh`) 어댑터 문서: [packages/dsh-session-handoff/README.md](./packages/dsh-session-handoff/README.md)

```bash
uv sync --group dev
uv run --project . pytest -q
agy plugin validate . --strict
npm --prefix packages/dsh-session-handoff run typecheck
npm --prefix packages/dsh-session-handoff run build
npm --prefix packages/dsh-session-handoff test
```

## 라이선스

[MIT](./LICENSE)
