# 依赖 × 插件接口面 矩阵

本表记录「哪些依赖升级会打破宿主导出面」的实测结论。判据统一是
`tools/dev/check-supported-ui.py <apk> --self-test`，对钉子
`tools/plugin-api/supported-ui.json`（当前 `market-1.0.8` / ui 1.0.8，两 ABI）。

升级前先查本表；表里没有的，必须真跑一次构建 + 预检，不要凭 POM 推测。

实测日期：2026-12-31（kotlin / chaquopy / haze / ktor / ujson 全部本轮实测）。

## 已钉死的依赖

| 依赖 | 现钉版本 | 安全上限 | 破坏点 | 首证 |
|---|---|---|---|---|
| `androidx.compose:compose-bom` | 2026.09.00 | `<2026.11` | compose 1.13 改写 foundation 顶层扩展 JVM 签名（LazyDslKt / LazyGridDslKt / PagerKt / SnapshotStateKt / PullToRefreshKt），预检 15 missing | 1.0.55，Release run 52951368455 |
| `androidx.compose.material3:material3` | 随 bom | `<1.5` | 1.5.0 把 Slider 的受控 value 改成只认 `SliderState` | 1.0.55 当轮改 3 文件 15 处 |
| `io.coil-kt.coil3:*` | 3.6.3 | `<3.7` | 3.7.0 硬依赖 compose 1.13，间接踩上面那条（预检 10 missing） | 1.0.53 验收单第 14 行 + 1.0.55 |
| `com.google.code.gson:gson` | 2.10.1 | `<2.11` | Hawk 2.0.1 二进制 jar 里 `HawkConverter` 的匿名 TypeToken 行为变化，单测红；不 fork Hawk 无法除根 | R14 |
| `dev.chrisbanes.haze:*` | 2.0.1 | `<2.1` | 2.1.0 起 `GlassOptics.depth` 由 `Float` → `OpticalSizeValue<Float>`、`blurRadius` 由 `Dp` → `OpticalSizeValue<Dp>`，`optics()` 改 `optics { transform }` DSL，`RfwGlass.kt` / `NavGlassSurface.kt` 编不过；光学模型重构还会改视觉。2.3.0 另压 compose 1.13 | 2026-12-31 本轮 |
| `org.jetbrains.kotlinx:kotlinx-coroutines-*` | 1.10.x | `<1.11` | 1.11.0 改写 channels 默认方法实现，`ReceiveChannel$DefaultImpls` / `SendChannel$DefaultImpls` / `BuildersKt.runBlocking$default` 消失 | 2026-12-31 本轮（经 ktor 3.6.3 暴露） |
| `io.ktor:ktor-client-android` | 3.1.0 | `<3.5` | 3.5.4 起要求 coroutines 1.11.0，间接踩上面那条；3.6.3 实测预检 6 missing | 2026-12-31 本轮 |
| `ujson` (pyramid) | 5.11.0 | `<5.12` | Chaquo（Python 3.10）镜像只收录到 5.11.0；5.12.0 / 5.13.0 均 `ResolutionImpossible`，构建断在 `:pyramid:installUniversalReleasePythonRequirements` | #22 合入后构建立即失败，本轮实测 |

## 已验证可升（本轮结论）

| 依赖 | 旧 → 新 | 结论 |
|---|---|---|
| `com.chaquo.python:gradle` | 17.0.0 → 17.2.0 | 只影响 python 运行时打包，不参与 Java 导出面；预检 PASS |
| `org.jetbrains.kotlin:kotlin-gradle-plugin` | 2.4.21 → 2.5.0 | 宿主导出面不变（apis ui:1 / hostApi 1 原样）；预检 PASS；单测 374 例 0 失败；边界测试通过 |

## 方法：三条判据，缺一不可

1. **能构建** —— `assembleUniversalRelease` 过（python 依赖只有这一步能验）。
2. **接口面不破** —— `check-supported-ui.py` 对钉子 ui 两 ABI PASS。这一步是
   `mobile-release.py:check_installed_ui(pinned=True)` 的本地等价物，Release 时才判太晚。
3. **不回归** —— 单测 + `testIndependentPluginBoundary`（后者不在 assemble 链上，必须显式跑）。

## CI 盲区：pip 类升级绿着却出不了包（已修，2026-12-31）

现象：ujson 5.13.0 合入时 Verify 报 success（`4d8fd894`），本地 `assembleUniversalRelease`
却死在 `:pyramid:installUniversalReleasePythonRequirements`（`ResolutionImpossible`）。
即 **pip 类升级在 Verify 上是绿的同时可能根本出不了包**。

现状：`tools/ci/check-python-reqs.py` 已进 Verify。它只读仓库事实（`minSdk` /
`abiFilters` / `pip { install }` / `requirements-lock.txt`），对每个 ABI 跑一次
`pip install --dry-run --only-binary :all: --platform android_<minSdk>_<abi> ...`，
**判定权完全交给 pip**，不自己猜 wheel 标签。正反实测：`ujson==6.1.0` 红且指名
`no matching distributions available for your environment`；`5.11.0` 两 ABI 通过。

两条实测教训，别重犯：

1. 自制 wheel 标签匹配会误报 —— `chaquopy-libxml2` / `chaquopy-libxslt` 的 wheel 只标
   `android_16` / `android_21`，但 pip 对 `android_24` 目标是接受的。真实构建一直通，
   自制匹配会把它判红：**判据必须是被模拟的那一方（pip），不是我们脑补的规则。**
2. Verify 必须与 `release.yml` 同版解释器：`pip==26.2`、`setuptools==84.1.0`。版本不同
   等于换了个判定器，绿灯不代表构建会过。`--no-build-isolation` 打 `jsonpath` wheel
   还需 `setuptools`，缺了会在 import 阶段直接崩（首跑 25s 挂在这里）。

## 待评估

- `androidx.activity` / `androidx.lifecycle`：haze 2.1+ 会要求 activity 1.13.0、
  lifecycle-runtime-compose 2.11.0，与当前是否相容未单独验证。
- `org.jsoup:jsoup`：core 声明 1.24.1。ktor 3.6.3 那次预检同时报了一个
  `jsoup.nodes.Element` 缺失，机制未单独定位（回退 ktor 后消失），
  该依赖目前没有独立 dependabot 条目。
