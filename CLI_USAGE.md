# ChainBeeT / PhiEditer / Phinity / osu!mania 转换工具

脚本文件：`cbt_osu_tool.py`

## 1) ChainBeeT -> osu!mania 7K

```bash
python cbt_osu_tool.py chain2osu -i input_chain.json -o output.osu --audio song.mp3
```

## 2) osu!mania 7K -> ChainBeeT

```bash
python cbt_osu_tool.py osu2chain -i input.osu -o output_chain.json --strict-7k
```

## 3) PhiEditer -> osu!mania 7K

```bash
python cbt_osu_tool.py phi2osu -i input.pec -o output.osu
```

## 4) osu!mania 7K -> PhiEditer

```bash
python cbt_osu_tool.py osu2phi -i input.osu -o output.pec --strict-7k
```

## 5) Phinity -> osu!mania 7K

```bash
python cbt_osu_tool.py phinity2osu -i input.phinity -o output.osu
```

按 Phinity v24 规则读取。仅转换参与判定的 Tap/Hold；过滤 Fake、Flick、Drag、预留 Bomb（Type 5）。其他未知类型兼容为 Tap 并提示 warning。Track 使用轨道原点进行七轨投影；常量音符 X/RelativeX 可折叠，其余动态事件与运行时扩展省略并给出诊断。

`LatinSongName` 写入 osu `Title`，原始 `SongName` 写入 `TitleUnicode`；没有罗马化曲名时使用原曲名。`--title` 显式覆盖两者。

## 6) Phinity -> PhiEditer

```bash
python cbt_osu_tool.py phinity2phi -i input.phinity -o output.pec
```

转换普通线上的 Tap/Hold/Flick/Drag，Keep/Release 按普通 Hold 处理；保留 Fake。支持基础位移/旋转/线性透明度、HoldStart/JumpToEnd 阶梯事件及整轨恒定的音符属性。Phinity 相对流速 1 输出 PE `cv 18`；恒定 Type 7 写入音符 `#`。Track 及其音符、Bomb 和不能可靠表达的动态功能省略并输出诊断。详见 [Phinity 转换约定](PHINITY_CONVERSION.md)。

静态 `LineLength: 0` 只隐藏线图形。有限正线长、Type 23 长度动画、Type 24 Z 景深、Type 25 Pitch 翻转和镜头轨均有专门诊断；全轨恒为 0 的 Z/Pitch 可安全省略。音频循环、脚本结算/计分、按钮和 Action 处理器不执行，输出不会自动复制循环音乐或生成动态音符。

## 7) Phinity -> ChainBeeT

```bash
python cbt_osu_tool.py phinity2chain -i input.phinity -o output_chain.json
```

音符选择和七轨投影规则与 `phinity2osu` 相同；`phinity2cbt` 为别名。BPM 段作为 ChainBeeT BPM 事件写出，以保持音符时间。

## 8) osu!mania 1–10K -> Phinity（绑定键位）

```bash
python cbt_osu_tool.py osu2phinity -i input.osu -o output.phinity
```

要求输入 `Mode: 3`，从 `CircleSize` 读取原始列数。直接生成当前 v24 原生谱面，每个 Tap 和 Hold 都写入一个 `KeySlots: [数字]`；不经过 PEC。键位按下表从左到右分配：

| Key 模式 | 默认物理键布局 | Phinity 槽位 |
| --- | --- | --- |
| 1K | Space | 5 |
| 2K | F J | 2 1 |
| 3K | F J K | 2 1 3 |
| 4K | D F J K | 4 2 1 3 |
| 5K | D F Space J K | 4 2 5 1 3 |
| 6K | S D F J K L | 7 4 2 1 3 6 |
| 7K | S D F Space J K L | 7 4 2 5 1 3 6 |
| 8K | S D F Space RightAlt J K L | 7 4 2 5 8 1 3 6 |
| 9K | S D F Space RightAlt J K L ; | 7 4 2 5 8 1 3 6 9 |
| 10K | A S D F Space RightAlt J K L ; | 0 7 4 2 5 8 1 3 6 9 |

槽位 `0` 是第十槽，对应默认 A／左小拇指，不表示未绑定。写入的是稳定槽位，玩家修改 Phinity 的物理按键设置后仍能沿用谱面绑定；键盘游玩由 Phinity 设置启用。

音符头尾按原始绝对毫秒时间换成原生秒值，不重新吸附或移动；保留红色 BPM 点及小数 offset，重复时刻采用最后一个 BPM。无 BPM 时使用 120。只输出 Tap/Hold，继承 SV、独立音效／采样、故事板不转换，小节 Divide 使用 4。

默认横向布局居中，并在 8–10K 时缩小间距以适应画面。`--rail-width` 指定 Phinity 坐标中的列距，`--center` 指定横向中心。仅写谱面，不复制音频等资源，资源文件须位于目标谱面工作区内；输入输出不可为同一文件。

`osu2phi` / `osu2chain` 继续沿用原有七轨投影，与这里按原始列数绑定的导入路径分开。Phinity -> PEC/osu/ChainBeeT 无法保留 KeySlots 时会给出诊断；现有 Phinity -> osu 路径仍为位置七轨输出。

## 既有转换规则（按 README.md）

- ChainBeeT 会保留：
  - Tap：`10/40`
  - Hold：`20/21/50/51`
- ChainBeeT 会过滤：
  - `22`（Middle Hold）
  - `30/31/32/33`（Chain 系列）
- PhiEditer 会保留：
  - `n1`（Tap）
  - `n2`（Hold）
- PhiEditer 会过滤：
  - `n3`（Flick）
  - `n4`（Drag）
- PhiEditer 轨道映射默认使用：
  - `Center=0`
  - `RailWidth=269`

- Phinity 时间表达式按 BPM `StartTime`、`StartBeat` 和 `BPM` 解析；BPM StartTime 使用毫秒，音符/事件裸时间使用秒，v1 先应用历史 offset 迁移。
- Phinity → PE 按 1920×1080 到 2048×1400 换算，并保留音符局部坐标和判定线归属。osu!mania/ChainBeeT 路径沿用原有基础 X 七轨投影，不输出演出事件。
- `PhiEditer -> Phinity` 未加入本工具，使用现有专用程序。

## osu! 输出的拍点校正

`phinity2osu`、`phi2osu`、`chain2osu` 共用整数毫秒输出规则。默认 `--snap-tolerance-ms 2`：仅对会产生至少 1 ms 常用拍点偏差、且偏差在 2 ms 内的音符头尾进行校正。每个实际写入时间的调整不超过 2 ms；终端的 `Timing` 行报告修改的头尾数量和最大调整。

长条首尾分别检查，但不会因吸附合并成零时长。符合 1/24、1/32、1/48、1/64 等更细网格的时间会优先保留，不强行改成常用细分；超过窗口的原始离网格时间也保留。osu 自身的常用细分检查仍可能报告这些音符，因此导出不承诺所有谱面零提示。

需要只按原始时间取整、不做拍点校正时：

```bash
python cbt_osu_tool.py phinity2osu -i input.phinity -o output.osu --snap-tolerance-ms 0
```

osu TimingPoints 的 offset 保留小数毫秒，避免把整个 BPM 段的拍点相位先行取整。Tap、Hold 头尾仍按 `.osu` 的整数毫秒写出。

## 验证

```bash
python -m unittest discover -s tests -p "test_*.py" -v
python maintenance/20261209-keys/verify_keys.py
```

当前键位回归自动生成 1–10K 的最小谱面，不依赖历史大谱面或旧 fixture。生成物位于项目内的临时目录，结束时自动清理。历史格式验证记录仍保留在 maintenance；当前键位验证见 `maintenance/20261209-keys/VALIDATION.md`。
