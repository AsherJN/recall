# Wine thread scheduling on Apple Silicon

Findings carried over from SteamDriver (`../macsteam`,
`environments/finals/tests/rosetta_nt/R26_CPU_PROFILE.md`, measured 2026-11-25 with THE FINALS on
the same Wine base). They apply to Recall because the mechanism is in wineserver, not in the game.
Not re-measured with Overwatch.

## Wine threads carry no QoS class

wineserver maps Windows thread priorities onto Mach policies (`server/thread.c`,
`apply_thread_priority`: precedence, extended, latency and throughput QoS tiers). Setting any one of
those four policies **opts the thread out of QoS for good**: afterwards `pthread_get_qos_class_np`
reads 0 and `pthread_set_qos_class_self_np` fails with EPERM (checked with a plain x86_64 test).
`THREAD_QOS_POLICY` through `thread_policy_set` is refused from user space. So macOS places Wine
threads by Mach base priority alone.

Windows priority → Mach base priority, measured (`ps -M`):

| Windows | idle | lowest | below normal | normal | above normal | highest | time critical |
|---|---|---|---|---|---|---|---|
| base priority | 0 | ~22 | ~27 | ~31 | ~36 | ~40 | 58+ |

## Base priority does not steer core placement

On Apple Silicon, which cluster a thread runs on follows its QoS class and thread-group
recommendations, which Wine threads lack. SteamDriver tried pushing below-normal threads into the
background band (`STEAMDRIVER_BG_THREADS=1`, `wine-server-bg-threads.patch`: importance ≤ −12,
base < 20) to move background workers off the fastest cores:

| 10-minute A/B, practice range | off | on |
|---|---|---|
| background workers on the fastest cluster | 40 % | 39 % |
| game thread on the fastest cluster | 98 % | 98 % |
| frame rate avg / 1 % low | 138.7 / 121 | 139.1 / 126 |
| frame time p99 of per-second max | 36.2 ms | 36.1 ms |

No effect; the switch stayed off and was not ported to Recall.

## Other costs found there

- Each Windows priority change costs ~43 µs (a server round trip and four or five
  `thread_policy_set` calls, made even when nothing changed). Unreal's workers change priority
  ~1,200 times a second; how often Overwatch does is not measured.
- What would actually change placement: letting threads keep a QoS class (not applying the Mach
  policies, or applying them in a way that leaves QoS settable) and giving the game's render and
  input threads a high one. Untried; it changes wineserver for every program.

See also [LATENCY.md](LATENCY.md) for where
key-to-screen time goes.
