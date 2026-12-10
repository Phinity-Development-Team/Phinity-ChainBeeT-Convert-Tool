# ChainBeeT / PhiEditer / Phinity / osu!mania 转换工具

![alt text](image.png)

## 前言

- 为什么我需要做这个？

目前 ChainBeeT 社区已经颇具规模，且已经有大量自制谱制作（尽管大多来自于 Malody 和 PE，即其他音游的制谱器），但是仍然缺少一个电脑端上的游玩。尽管 ChainBeeT 类型的谱面大多是双指谱，但是我认为能分享到 osu!mania 社区是一件很有意义的事情，毕竟 ChainBeeT 绝大部分谱面都是以 7key 格式制作的。

## ChainBeeT 谱面格式简述

我们参考 ChainBeeT Chart Renderer 项目的 Python 转换代码, 以下是单个音符的数据类型, 包括其他事件 (变速、变BPM) 等都在这里面:

```python
class NoteRawInfo(NamedTuple):
    beat_plus: int
    position_split: int
    beat_split: int
    position_idx: int
    beat_idx: int
    note_type: int
    raw_params: list[int | float]

```

其中 ChainBeeT 的时间是按照小节制的, 且一小节为 4 拍. 例如 $beat\_ plus = 1, beat\_ split = 16, beat\_ idx = 3$ 代表了第 $(1+3/16)*4=\frac{19}{4}$ 拍.

Note 的类型由以下分类定义，在本项目中，我们会忽略掉 Wide Note 的宽度, 过于密集的 Chain 类型

```python
# Type 1: Play BPM
# Type 2: BPM Change
# Type 3: Time Scale
# Type 10: NormalNote
# Type 20: ChargeBeginNote
# Type 21: ChargeEndNote
# Type 22: ChargeMiddleNote
# Type 30: ChainBeginNote
# Type 31: ChainEndNote
# Type 32: ChainMiddleNote
# Type 40: WideNote
# Type 50: WideChargeBeginNote
# Type 51: WideChargeEndNote

```

> 我们会过滤掉一些 osu!mania 中不受支持的类型, 例如带有 Middle 的长条键，和所有的 Chain 按键。
> > 关于 ChainBeeT 谱面格式更多的细节 (例如 raw_params) 参考此项目的 parser.py 和 renderer.py

## PhiEditer 谱面格式简述

PhiEditer 的谱面格式非常简单, 但是作为一个无轨特殊玩法音游, 自然无法直接嵌入到 osu!mania 中, 因此我们忽略掉演出部分, 只关注单个 Note 的部分.

``` pec
n1 0 12.500 0.000 1 0
# 1.00
& 1.00
n2 0 752.500 752.665 -269.000 1 0
# 1.00
& 1.00
n3 0 681.000 538.000 1 0
# 1.00
& 1.00
n4 0 738.666 538.000 1 0
# 1.00
& 1.00
```

其中 `n1` 代表了这个音符是 tap, 即 ChainBeeT 中的类型 10; `n2` 代表了这个是音符是 hold, `n3` 代表了这个音符是 flick 而 `n4` 代表了这个音符是 drag. 但是后面两种音符都没有办法直接套入到 osu!mania, 可以直接 discard!

其他开头的类型, 例如 `cm`, `cp` 都是属于判定线表演的内容, 我们可以直接忽略!

我们一个参数一个参数地讲解单个 Note 的参数.

首先是 `n1` 后的第一个参数 `0`, 这表示这个 note 在第 0 判定线, 我们直接忽略! 第二个参数为 `12.5` 代表了这个音符在第 12.5 拍上被击打 (注意这里是拍, 而 ChainBeeT 用的是小节), 第三个参数 `0.000` 代表了这个音符的 X 坐标为 0, 后面两个参数都不用管! 带有 `#` 和 `&` 的这两行也可以直接忽略, 都是表演的东西!

其次是 `n2`, 第一个参数和上面的是一样的, 唯一的不同点就是用了两个参数来表示这个音符的开始和结束的时间点, 即这个 Note 是从第 752.000 拍持续到第 752.665 (其实就是 $752\frac{2}{3}$), 后面的也是一样的了.

> 问题1: 这里的时间点是小数, 而 ChainBeeT 的是分数, 这两个可以互相兼容吗?
- 首先分数当然是可以兼容到小数的, 而反过来只需要限定一个最大的误差, 然后检索最小的分母就行了, 我这里推荐误差是 $0.002$, 因为本身就是取到小数点后三位.

> 问题2: 为什么是坐标而不是轨道? 我怎么知道这个音符在第几轨?
- 这里可以看 PhiEditer2ChainBeeT 的源代码, 这里我们假设谱师只想写 7k 的纯配置无表演谱面, 只需要配置:
```typescript
const Center:number=0; // 中心位置
const RailWidth:number=269; // 轨道距离

NoteList[i].NotePosition =  NoteList[i].NotePosition - Center
let rail = approximateFraction(NoteList[i].NotePosition / RailWidth);
```
- 如果轨道数不是7, 直接抛弃.

## osu!mania 1–10K 导入 Phinity

```bash
python cbt_osu_tool.py osu2phinity -i input.osu -o output.phinity
```

直接生成原生 v24 谱面，按原始列数为每个 Tap/Hold 写入 `KeySlots`。例如 5K 的 D、F、Space、J、K 对应槽位 4、2、5、1、3；3K 使用 F、J、K，8K 的两个中间列使用 Space、右 Alt。完整 1–10K 表和可选列距见 [CLI 用法](CLI_USAGE.md)。导入保留原始音符时间和红色 BPM，不重新吸附，不复制资源。

## Phinity 谱面格式简述

Phinity 的 `.phinity` 是按节组织的 UTF-8 文本格式。当前读取与兼容规则已核对到 **Phinity v24**，见 [Phinity 转换约定](PHINITY_CONVERSION.md)；本目录 `Editor Plan.md` 是历史 v2 快照。本转换器读取 BPM、普通判定线、Track、音符和事件记录，并保留不执行的扩展节数据，按目标格式的表达能力输出：

- 时间表达式 `[BPMId:Beat+Numerator/Denominator]` 按 BPM 对象的 `StartTime`、`StartBeat`、`BPM` 换算为毫秒。
- osu!mania/ChainBeeT 使用原有基础 X 七轨映射。PE 输出保留判定线和音符局部 X，并从 Phinity 1920×1080 换算到 PE 2048×1400。
- Phinity -> osu!mania / ChainBeeT 只输出参与判定的 Tap（Type 1）和 Hold（Type 2），过滤 Fake、Flick、Drag 和预留 Bomb（Type 5）；其他未知音符类型按兼容规则视为 Tap 并提示 warning。Track 按轨道原点投影到七轨，不使用音符的视觉 X 偏移。
- `Variant: keep` 和 `Variant: release` 都是 Type 2 Hold 的变体，转换到 osu!mania、ChainBeeT 或 PEC 时按普通长条的基础类型处理，不会被当作未知音符过滤。
- Phinity -> PhiEditer 保留四种基础音符、基础位移/旋转/线性透明度和阶梯流速（Phinity 1 = PE 18）。支持将 HoldStart / JumpToEnd 转为瞬时事件，并折叠整轨恒定的音符 X、RelativeX、Speed 和 Size。整轨恒定的 Type 7 距离倍率写入音符速度，不写成 `cv`。
- PEC 无法等价表达 Track 的路径和原点判定，因此省略 Track 及其音符；混合谱面的普通线继续转换。Round 外观仍按基础类型转换并提示外观损失。Bomb 始终过滤；AlwaysPerfect、动态音符属性、路径参数、Range 8 对象事件、脚本和故事板等省略并给出诊断。
- v16–v23 的音频循环、脚本计分/结算、交互按钮、Prefab 查询与 clone 返回值、镜头轨/绑定、Type 23 线长、Type 24 景深和 Type 25 Pitch 均按各自语义识别或诊断；不执行脚本、不烘焙镜头。普通线的静态 `LineLength: 0` 可保留为隐藏线图形，附属音符不受影响；全轨恒为 0 的 Z/Pitch 可作为中性状态安全省略。
- osu 元数据分别使用 `LatinSongName`（缺省回退 `SongName`）作为 `Title`、`SongName` 作为 `TitleUnicode`；`--title` 同时覆盖两者。额外语言别名和 `IsNsfw` 分类无法在目标格式中完整对应，会给出诊断。
- PhiEditer -> Phinity 不属于本工具范围，使用已有专用程序。
- v24 的事件在显式提供 Type/Target 时保留绑定，不因负 EventX 改绑；旧版本仍按旧槽位公式解析。原生 `KeySlots` 可读入；目标格式无法保存绑定时会报告损失。

所有 osu! 输出默认对 2 ms 内的微小拍点偏差进行有限校正，覆盖 Tap 与 Hold 首尾，同时保留 TimingPoints 的小数 offset。使用 `--snap-tolerance-ms 0` 可关闭拍点校正；细分节奏和窗口外的时间不会为消除提示而强制移动。详见 [CLI 用法](CLI_USAGE.md#osu-输出的拍点校正)。

## osu!mania 谱面格式简述

我不太了解, 你可以直接看这个文档:

https://osu.ppy.sh/wiki/zh/Client/File_formats/osu_%28file_format%29

## 技术困难点在哪里?

最大的技术困难点其实在于 BPM 变化带来的各种计算, 因为 osu!mania 的每个 BPM 都是给以毫秒为单位的时间点而非拍数, 这让这两套系统写起来特别费力. 从 ChainBeeT / PhiEditer 转过去会比较容易, 因为 osu!mania 每个音符的击打时间也是用毫秒为单位的. 但是反过来还要计算在第几拍费时费力.
