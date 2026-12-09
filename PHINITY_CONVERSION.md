# Phinity → PhiEditer（PEC）兼容范围

核对日期：2026-12-09；读取与兼容规则覆盖 Phinity v1–v24，输出范围以本文为准。当前工作区的 v24 事件绑定、KeySlots 与默认键位依据 `D:/pii/phinity` 的 `Docs/zh/Editor Plan.md`、`PhinityNativeChartParser`、`ChartKeyboardSlots` 和 `ChartKeyboardPlaySettings`。本轮文件哈希见 `maintenance/20261209-keys/upstream-source.json`。v16–v23 扩展的前轮核对记录见 `maintenance/20261202-v23/upstream-source.json`；HEAD 之外的工作区改动同样属于核对依据。

```bash
python cbt_osu_tool.py phinity2phi -i input.phinity -o output.pec
```

`phinity2pec` 是相同命令的别名。转换输出静态 PEC；不运行变量、脚本或 Prefab。被省略的事件、属性或扩展节会在终端列出诊断。输入文件不会被写回。

## 时间、坐标与流速

- BPM 的 `StartTime` 是毫秒；音符/事件的裸数字时间是秒。`[id:beat+n/d]` 按被引用 BPM 的局部 `StartBeat` 和绝对 `StartTime` 解析。
- v1（包括未声明版本）按原生迁移规则，将最早 BPM 的 `StartTime` 再加到所有 BPM 时间上；v2–v24 不做这次加法。v15→v23 不重新编码 BPM 或音符时间；v24 的事件寻址变化见下文。负时间通过 PEC 首行 offset 保留。所有 BPM 变化均写 `bp`。高于 v24 的输入继续只读已知字段，并在各输出路径提示版本警告。
- Phinity 坐标基准是 1920×1080，PE 是 2048×1400。音符局部 X 乘 `2048/1920`；判定线 X/Y 分别乘 `2048/1920`、`1400/1080`，再加 PE 中心 `(1024,700)`。音符保留所属判定线，线 ID 重排为连续整数。
- PE 旋转角与 Phinity 反号。不根据屏幕比例进一步调整角度。
- **Phinity 相对流速 1 = PE 18**。输出 `cv` 值乘 18；不要使用早期的 20，也不要套用官谱 `speedEvents` 的 6.48 runtime speed 单位。
- Type 6 是积分型相对流速；Type 7 是瞬时距离倍率，两者不能互换。整轨恒定的线 Type 7 可以乘入各音符的 PEC `#` 速度；整轨恒定的音符 Type 7 覆盖线倍率，再乘音符自身 Speed。倍率按原生规则夹到非负数。动态 Type 7 仍然省略。

## 可输出的基础事件

| Phinity 判定线事件 | PEC | 范围 |
| --- | --- | --- |
| Type 1/2，X/Y | `cp` / `cm` | 瞬时事件、线性动画；非线性 X/Y 须能共用相同区间和缓动，或另一轴静止 |
| Type 3，Rotation | `cd` / `cr` | 瞬时事件及无需切割的基础缓动动画 |
| Type 4，Alpha | `ca` / `cf` | 0..1，乘 255；渐变仅线性 |
| Type 6，Relative Speed | `cv` | 瞬时赋值、起止值相同的常值段 |

基础动画仅输出普通线的 Range=0、EventZ=0、固定数字端点、无缓动截断/自定义表达式的轨道。位移和旋转使用已核对的 Ease 1..29；Ease 30 不输出。Ease 31（HoldStart）在区间内保持 StartValue，到终点切为 EndValue；Ease 32（JumpToEnd）从起点切为 EndValue。这两种缓动转为 PEC 瞬时位置/角度/透明度/流速事件，允许跨 BPM，不把原生 31/32 编号写进 PEC。

首事件开始前保持 StartValue；瞬时事件在发生时写 EndValue。线性动画跨 BPM 时按毫秒进度拆段，避免改成拍数进度后改变速度；跨 BPM 的其他非线性动画不输出。`HideVisual: 1` 输出线透明度 0，不改变附属音符的 Fake 或判定状态。UI 绑定无法保留，输出诊断。

如果一条属性轨道包含表达式、分层、重叠或不支持的缓动，省略整条该属性轨道，避免删除中间片段后改变后续动画起点。X/Y 因 PEC 共用 `cm`，无法准确组合时同时退回静态位置。不会将连续流速曲线采样近似成大量 `cv`。

负 EventX 只重解释 Range=0/1，采用原生解析器/编辑器的实际公式：

```text
slotIndex = max(0, floor(-EventX - 1))
lineId = slotIndex // 5
type = [1, 2, 3, 4, 6][4 - slotIndex % 5]
```

这与 canonical 示例一致：Line 0 的 `-5,-4,-3,-2,-1` 对应 X、Y、旋转、透明度、相对流速。仅 Range=0/1 参与本转换器的负槽位重解释；Range 8 和未知 Range 不参与。v1–v23 的负 EventX 优先推导；**v24 同时显式提供 Type 和 Target 时使用显式绑定**，只有缺少其中一个字段的负列简写仍按公式推导。v24 的 Track 事件统一放在 Range 0；本转换器仍按目标线 Kind 判断并省略不能等价表达的 Track 动画。

## 音符及省略项

原生 `KeySlots` 随音符可选属性读取，`[0]` 是有效的第十槽绑定。PEC 没有对应项；现有七轨输出路径也不按原生槽位重新排轨，会明确提示绑定损失。需要从 osu!mania 生成带槽位的原生谱面时使用 `osu2phinity`，完整映射与范围见 [CLI 用法](CLI_USAGE.md)。

Tap/Hold/Flick/Drag 分别写 `n1/n2/n3/n4`；Keep/Release 按普通 Hold 输出。保留 Fake、Speed、Upright 的方向结果和 Size（PEC `#`/`&`）。非长条可省略 EndTime；支持紧凑行和 `Id:` 字段块。未知基础类型按原生兼容规则转 Tap。

**Type 5 是预留 Bomb，所有目标均过滤并提示，绝不按未知类型转 Tap。** 其他未定义类型保留原有兼容 Tap 行为。

以下 Range=1 属性在整条轨道的所有 StartValue/EndValue 都是同一个有限数字、EventZ=0 且没有表达式或缓动截断时可以折叠：

| Type | 静态结果 |
| --- | --- |
| 1，X | 覆盖音符局部 X，包含长条尾部的 X 锁定 |
| 8，RelativeX | 在音符及长条尾部局部 X 上追加偏移 |
| 7，Speed | 覆盖所属线 Type 7 倍率，并写入 PEC `#` |
| 11/12，Size | 替代静态 Size，写入 PEC `&` |

两个 Size 别名必须一致；存在动态或冲突的别名时两者都不折叠。任何一个片段改变数值、包含表达式或分层时，不会只提取其中的常量片段，也不按音符判定时刻采样。

`Appearance: Round` 不新增音符类型；普通线的圆形 Tap/Drag/Keep 仍按基础类型输出，并诊断圆形外观损失。`AlwaysPerfect: 1` 的判定规则、Fake 的 `IsDisappearImmediately: 0/false` 渐隐收尾均无法写入 PEC，会明确诊断；后者不把 Fake 变成真实音符。

以下功能只报告省略，不烘焙或执行：动态音符属性、动态相对坐标、GlobalAlpha、动态 Type 7、动态缩放、RGBA 颜色通道（Type 18–21）、变量/属性绑定、规则区域、音频跳转、Prefab、Script、故事板（含 v10 的 GIF/矩形/UI）。动态生成的音符不会出现在结果中。非默认音符透明度、EndX、YOffset、VisibleTime、JudgeMultiplier、IsHiddenUnderLine、HoldLength、颜色等不具有本转换器支持的 PEC 对应项。非默认 ViewportMode 也报告损失，PEC 不保存 Phinity 的视口适配规则。

## Track 与 v11–v15 扩展

`Kind: Track` 的路径、圆形圈头、独立不透明度、PathParameters 和 `TrackBodyMode: Ray/Line` 保留在读入模型的字段中，转换器不执行路径或变量表达式。

- PEC：Track 及其附属音符整体省略并提示该线 ID。曲线路径和“判定在原点、X 仅作视觉偏移”的规则不能由普通 PEC 线等价表达。混合谱面的普通线继续转换；父轨道的静态位置/角度仍可供普通子线展开。
- osu!mania / ChainBeeT：按原有基础 X 七轨投影规则使用 Track 的原点，忽略该 Track 音符的视觉 X。过滤 Fake、Bomb、Flick、Drag；普通 Hold、Keep、Release 均按长条输出。整轨恒定的普通音符 X/RelativeX 可以折叠，其他动画和玩法扩展提示省略。
- Range 8：对象目标使用显式 Target，负 EventX 不重解释成旧基础槽位。Type 22 路径表达式切换以及其他对象事件均给出诊断；不会误写成普通线 `cv` 或移动事件。v13 及更早的 Track Range 0 事件同样不会进入 PEC 普通线输出。

## v16–v23 扩展

扩展节的非空非注释原始数据行保存在输入模型 `extension_data` 中，重复节按出现顺序合并。它们不进入普通音符/事件列表，不运行其中的代码，也不写回输入文件。识别版本不代表目标格式能够保存全部玩法和演出。

| 版本 | 新内容 | 转换边界 |
| --- | --- | --- |
| v16 | `[Playback Information]`；Prefab 局部故事板、创建平移 | 明确诊断 ScoreMode、EndMode、AudioLoopStart/End；不复制循环音乐、不运行脚本计分/结算、不生成实例 |
| v17 | `[Button Information]`、`[Button Script Information]` | 按钮和 Action 处理器分别诊断，不转换成需要击打的音符 |
| v18–v19 | Prefab 判定查询、clone 返回实例 ID | 输入代码保留为字符串并省略；不访问实例、不读取其资源、不执行 clone |
| v20–v21 | `[Camera Information]`、TargetKind Camera 变量绑定 | 分别诊断镜头关键帧与绑定；不把镜头坐标当作判定线位移，不做透视烘焙 |
| v22 | 静态 LineLength、Type 23 长度事件 | PEC 可用透明度 0 保留静态零长度的隐藏线效果；正长度及长度动画诊断省略，七轨忽略线图形 |
| v23 | Type 24 几何 Z、音符 Type 25 Pitch | 非中性值/动画按名称诊断省略；整轨固定 0、无表达式/分层/截断时可作为中性状态安全移除 |

`LineLength` 使用 0..65536 原生范围；非法值按原生策略回退默认宽度并诊断。隐藏线图形不会把音符变成 Fake。Type 23 长度动画整体省略，输出保留基础静态长度的可表达结果，不能据此认为长度动画已保留。

Type 24 的几何 Z 与 `EventZ` 分层是不同属性；不把景深叠加到 X/Y 或流速。Type 25 只对音符有原生语义，不能当作普通判定线旋转。Camera 绑定可以在没有 Camera 关键帧时存在，也会给出诊断。

原生元数据 `LatinSongName` / `SongName` 分别写入 osu 的 `Title` / `TitleUnicode`；缺少罗马化曲名时回退原曲名。额外 `SongName_*` 语言别名和非默认 `IsNsfw` 分类保留在输入元数据并报告输出损失，不把分类标记伪装成目标格式内容过滤能力。

## 父子线与输入校验

父子线按基础 X/Y 和旋转做一次静态展开；继承动画和子线的位移/旋转动画不输出，并提示诊断。负透明度会隐藏附属音符，不能等价映射到普通 PEC 透明度；这类动画轨道省略，静态负透明度仅夹到 0 并提示损失。

因此输出保证的是上述受支持部分的静态转换，不保证含扩展功能的谱面与原谱演出一致。未在 PE 编辑器中完成实机预览验收。

重复 BPM/判定线/音符 ID、非有限 BPM/坐标、非法必要时间等会拒绝转换。所有路径都保留输入文件；转换器不写回 `.phinity` 或升级其版本号。

## 验证

2026-11-18 追加 osu! 整数毫秒拍点校正：默认对 2 ms 窗口内、会触发至少 1 ms 常用拍点偏差的音符头尾进行有限吸附；`--snap-tolerance-ms 0` 关闭。TimingPoints 的 offset 保留小数，长条不会因首尾吸附而坍缩，更细的节奏及窗口外的离网格时间保留。该步骤仅用于 osu! 输出，不改变 PEC / ChainBeeT 的事件转换规则。参数与边界见 [CLI 用法](CLI_USAGE.md#osu-输出的拍点校正)，问题复现及验证见 `maintenance/20261118-snap/VALIDATION.md`。

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

回归覆盖速度单位、坐标/旋转、负 EventX、Range 8 隔离、Track 投影和省略、Bomb/Fake 过滤、圆形外观及判定规则诊断、常量音符属性、31/32 阶梯、冲突 Size、重复 ID、版本迁移、秒/毫秒、负时间、跨 BPM 动画、重复转换不修改输入模型以及不支持轨道的整体省略。

混合 v15 样例：`tests/fixtures/phinity-v15.phinity`。维护前源文件及 SHA-256 保存在 `maintenance/20261117-v15/before/` 和同级 `before-sha256.json`；当前验证记录见 `maintenance/20261117-v15/VALIDATION.md`。这些是静态和命令行验证，不代表 PE、osu!mania 或 ChainBeeT 的实际播放验收。

v23 历史验证记录为 `maintenance/20261202-v23/VALIDATION.md`；当前键位回归使用 `tests/test_mania_phinity.py` 和 `maintenance/20261209-keys/verify_keys.py`，自动生成最小样例并清理临时输出。历史 v15/v23 脚本依赖其对应样例，不将历史结果视为本轮重新运行的证据。
