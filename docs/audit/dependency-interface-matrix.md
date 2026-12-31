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
| `lxml` (pyramid) | 5.3.0 | `<6` | 6.2.1 在 chaquo 索引上没有 android_24_<abi> 的轮子，`constraint lxml==6.2.1` + `no matching distributions available`；:`installUniversalReleasePythonRequirements` 直接红，本机同一道门禁 exit 1 | #21 误合（f14915c0）后 main 连红两轮，回退 a53ae40c |
| `com.squareup.okhttp3:okhttp` | 3.12.11 | `<5` | 5.5.1 下 core 两处 cannot find symbol：`util/OkGoHelper.java:50` 与 core 内嵌副本 `okhttp3/dnsoverhttps/DnsOverHttps.java:41`；`:core:compileMedia3UniversalReleaseJavaWithJavac` 红。要升得先重写这两处，属独立改造 | 2026-12-31 预检 run 53009971262（#35 已关闭） |

## 已验证可升（本轮结论）

| 依赖 | 旧 → 新 | 结论 |
|---|---|---|
| `com.chaquo.python:gradle` | 17.0.0 → 17.2.0 | 只影响 python 运行时打包，不参与 Java 导出面；预检 PASS |
| `com.github.bumptech.glide:glide` | 4.16.0 → 5.0.10 | 预检 PASS（dry_run 53009965952，precheck/glide-5.0.10）：钉住的 ui 1.0.8 仍能加载，check_installed_ui 无 missing；#34 已合并 |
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

## 已实测（别再当"未评估"重查一遍）

- **kotlinx-coroutines**：`1.11.0` 删掉 `ReceiveChannel$DefaultImpls` /
  `SendChannel$DefaultImpls` / `BuildersKt.runBlocking$default`，钉子的 ui 1.0.8 一直在用。
  实测（2026-12-31）：只把 ktor 3.1.0→3.6.3（它要求 coroutines 1.11.0），
  `check-supported-ui.py` 立刻报 **6 missing**；回退 ktor（coroutines 回 1.10.1）重建即 PASS。
  **这条比 ktor 更根本**：任何库把 coroutines 抬到 1.11 都会踩，所以上限写死在 `1.10.x`。
- **io.ktor:ktor-client-android**：可用上限 **3.4.x**。3.5.4 起要求 coroutines 1.11.0，
  3.1.0=1.10.1、3.3.0=1.10.2 都在安全区。
- **dev.chrisbanes.haze**：2.1.0 起重写玻璃光学模型（`depth` → `OpticalSizeValue<Float>`、
  `blurRadius` → `OpticalSizeValue<Dp>`、`optics()` 改 DSL），宿主 `RfwGlass.kt` /
  `NavGlassSurface.kt` 编不过；2.3.0 还把 compose 顶到 1.13。上限 `2.1`，可用只有 2.0.1。
- **compose-bom / material3 / coil3**：见本文件上方矩阵；1.0.55 那次
  （Release run `52951368455`）就是被 `check_installed_ui(pinned=True)` 拦下的，
  `Host upgrade breaks released UI 1.0.8: 15 missing`，其中三条指名
  `CornerBasedShape` / `SolidColor` / `org/jsoup/nodes/Element`。

## 仍待单独验证

- `androidx.activity` / `androidx.lifecycle`：haze 2.1+ 会要求 activity 1.13.0、
  lifecycle-runtime-compose 2.11.0。haze 已被钉在上限，这项暂时不阻塞；真要放开 haze
  必须先单独验这一组。
- `org.jsoup:jsoup` 目前**没有**独立的 dependabot 条目，靠 `core/build.gradle` 手钉 1.24.1。
  已知事实：1.24.1 把 `Elements` 的父类从 `ArrayList` 改成 `Nodes`，历史包记录的
  `C|Lorg/jsoup/nodes/Element;|1|Lorg/jsoup/nodes/Node;|` 串对不上就断裂。
  注意这是**另一件事**：`jsoup.nodes.Element` 那次缺失是随 ktor 3.6.3 一起报出来的，
  回退 ktor 后消失，机制仍未单独定位 —— 别把它和 Elements 父类那条混成一条。
