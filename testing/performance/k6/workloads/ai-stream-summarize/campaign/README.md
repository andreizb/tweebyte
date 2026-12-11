# AI streaming benchmark

The primary grid tests W0 (scripted SSE), W1 (chat SSE) and W2 (chat SSE with a tool call)
on MVC pinned, MVC handoff and WebFlux. For each workload, all three arms use identical
offered rates and repetition counts. [campaign.json](campaign.json) defines the complete
grid. Unless listed below, each rate has one repetition per arm.

| Workload | Offered rates (requests/s) | Rates with five repetitions |
| --- | --- | --- |
| W0 | 10, 25, 50, 75, 100, 125, 150, 175, 190, 200, 205, 210, 215, 220, 225, 230, 250, 260, 275, 285, 300, 350, 400, 500, 650 | 205, 210, 215, 220, 225, 230, 260, 275, 285 |
| W1 | 10, 25, 50, 75, 100, 125, 150, 175, 190, 195, 200, 205, 210, 215, 220, 225, 250, 300, 350, 400, 500, 650 | 190, 195, 200, 205, 210, 215, 220 |
| W2 | 10, 25, 50, 75, 100, 120, 125, 130, 135, 140, 145, 150, 155, 175, 190, 200, 210, 225, 250, 300, 350, 400, 500, 650 | 120, 125, 130, 135, 140, 145, 150, 155 |

The same command includes the output-length and buffered controls, MVC pinned pool sweep
(T=200/400/800), and local Qwen prompt-size probe. The Qwen handoff check reports framing
only in a separate output directory because complete model responses cannot be confirmed.
Transport errors and rejected or unlaunched requests are reported separately from
success-only latency. See [results](../../../../../RESULTS.md#4-ai-streaming-results).

## Run on a native macOS host

Start from an interactive Terminal.app session in the repository root. Close AdGuard,
Ollama, OpenCode and unrelated workloads. Do not start a parallel test on the measured host.
Use Homebrew Bash, Temurin 21.0.13.1, Maven 3.10.2, k6 2.4.0, Python 3 and the native Postgres, Redis and
Vault binaries. Set `JAVA_HOME` to that JDK (or `AI_JAVA_HOME` to override it) and make Java, Maven and k6 visible to the shell. Generate
local gitignored TLS fixtures in this checkout and set up the listen backlog:

```sh
./deployment/docker-compose/tls/gen-certs.sh
sysctl -n kern.ipc.somaxconn      # record the original value first
sudo sysctl -w kern.ipc.somaxconn=4096
```

For the live probe, serve the pinned Qwen3.5-4B-MLX-4bit model on the same host with
mlx-lm 0.32.2. Use the model digest in the [performance guide](../../../../README.md).
Set `LIVE_LLM_MODEL` to its on-disk directory and `LIVE_LLM_BASE_URL` to the loopback
endpoint. Use a host-local model server, not a remote endpoint.

```sh
./testing/performance/k6/workloads/ai-stream-summarize/run.sh campaign --dry-run
./testing/performance/k6/workloads/ai-stream-summarize/run.sh campaign
```

The dry run prints the exact manifest and estimated time without starting services or
generating load. Run the same command to resume. Outputs are under
`testing-results/performance/k6/ai-streaming-campaigns/`; inspect `status.txt` and
the per-cell status table for completeness. Do not change settings to resume into the
same result directory. Restore the original listen backlog after all timed runs finish.

## Planner checks

```sh
python3 testing/performance/k6/workloads/ai-stream-summarize/campaign/test_plan.py
```
