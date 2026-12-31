# RCprobe

How much resistance and capacitance does this net have, to what, and where does it come from? RCprobe answers while you draw: a plugin for
[Layout 3D Viewer](https://github.com/chloeyntu-byte/layout-3d-viewer), a command line and a Python package. **Fast estimates for layout iteration, not sign-off
extraction.** It knows no process, layer or cell by name; the process data are yours and stay in your files.

![Quick on one net: total capacitance, highest resistance and the five strongest couplings in the panel, each labelled where it is in 3D](docs/screenshots/quick.webp)

[中文说明](#中文说明) · [The VL3D suite](#part-of-the-vl3d-suite) · [Window and modes](docs/UI.md) · [Method and accuracy](docs/METHOD.md) · [Python, command line, HTTP](docs/API.md) · [New PDK](https://github.com/chloeyntu-byte/vl3d-probecore/blob/main/docs/PORTING.md)

* **Quick**, for the net you are drawing: type or click it and in a few seconds have its R to the devices, its C and the five strongest
  couplings, each with a link in 3D to where it is. After a change of the layout the same net is updated by itself.
* **Full extraction**, on request: a table of every net with its capacitance split (ground, substrate, coupling), strongest aggressor and
  R from its port or driver to the farthest device, or the reason why it has none; and a table of net-to-net couplings with the minimum spacing. Search, grouping,
  CSV / JSON export, names of the schematic from its netlist or an LVS run. A row selects
  the net in 3D and colours it by where its capacitance sits; R between any two end points shows which wire or via array
  it is lost in.
* **Coupling neighbours**: the strongest neighbours of the selected net, each in its own colour with a line to the place where they
  couple most; filter by mechanism (area, fringe, lateral).
* **Command line**: `rcprobe table top.gds …` reads GDSII or OASIS and writes both tables, `rcprobe compare old.gds new.gds …` tells net by net what a change of the
  layout did to C, R and couplings.
* **Its own window**, like the result browser of an extraction tool, with or without the viewer:
  `python -m rcprobe ui top.json.gz --tech my.tech.json --vl3d-home /path/to/layout-3d-viewer`. See [UI.md](docs/UI.md).

**Input**: a layout. **Method**: R from a 2-D sheet network per layer with via arrays; C from the cross-sections at every edge,
put together from 2-D field solutions of your layer stack, which are computed when they are first needed ([METHOD.md](docs/METHOD.md)).
**Accuracy**: straight lines, via arrays and plates are exact, corners within a quarter square, cross-sections of several conductors
within 6 % of a field solution (`tests/`). Against a sign-off extractor (private designs, nets over 0.1 fF) the median error of a net's total C was
1–10 % on 65 nm layouts, with 90 % or more of the nets within ±15 % on most of them (77 % and 87 % on two oscillator cores with many short pads of thick metal), but
5–20 % on three small 180 nm modules. R from the port of a signal net to its devices: a median error of a few percent up to 10 % when the technology file has the PDK's tables of line width, resistivity and thickness, up to
17 % without them; supplies, ground and the nodes of a cross-coupled pair can be off by tens of percent, ground by a factor of two. Single nets are off by more, up to 40 %: supplies over interdigitated capacitors, thick pads, straps between capacitor units, resistances
below 1 Ω. Part of that is a matter of what is counted: `--convention signoff` counts as rule-based extractors were seen to (93 % on both of those cores), though it is not the better one
for every net. [METHOD.md](docs/METHOD.md) lists the known deviations and their reasons. The first
layout of a technology takes some seconds longer. Both tables of a layout with about 200 000 shapes and 2200 nets took 73 s and 2.3 GB of memory, one run by itself on 16 cores; several
at once are slower, and their memory adds up. An export as a netlist is experimental ([PEX_MODEL.md](docs/PEX_MODEL.md)).

| | |
|---|---|
| ![Table of all nets with C, R max, coupling and top aggressor; the selected net coloured by where its capacitance sits](docs/screenshots/full-extraction.webp) | ![The coupling neighbours of one net, each in its own colour with a label at the strongest place](docs/screenshots/neighbours.webp) |
| **Full extraction**: every net in a table; a row colours the net in 3D | **Coupling neighbours** of one net |
| ![RCprobe in a window of its own: the table of nets, and capacitance, neighbours and resistance of the selected one](docs/screenshots/window.webp) | ![The way from the pin of a net to its farthest device, coloured by resistance, with the most resistive wires and vias labelled](docs/screenshots/resistance.webp) |
| **Its own window**, without the viewer | **Resistance**: which wire or via array it is lost in |

The pictures show the example "LC oscillator with currents" of the Iprobe plugin, a fictional layout.

## Part of the VL3D suite

![Layout 3D Viewer is the engine; RCprobe, Iprobe and EMprobe add analysis to it; RCprobe and Iprobe share the Python backend probecore; EMprobe runs in the browser only](docs/suite.svg)

| Repository | What it is |
|---|---|
| [layout-3d-viewer](https://github.com/chloeyntu-byte/layout-3d-viewer) | the engine: opens, searches, cuts and draws the layout. Every plugin needs it |
| [vl3d-rcprobe](https://github.com/chloeyntu-byte/vl3d-rcprobe) | RCprobe: how much R and C a net has, to what, and where it comes from |
| [vl3d-iprobe](https://github.com/chloeyntu-byte/vl3d-iprobe) | Iprobe: which wire or via carries more than its layer allows, with simulated currents |
| [vl3d-emprobe](https://github.com/chloeyntu-byte/vl3d-emprobe) | EMprobe: how far the field of a coil reaches, and how much of a line carries current |
| [vl3d-probecore](https://github.com/chloeyntu-byte/vl3d-probecore) | the Python backend RCprobe and Iprobe share; the viewer starts it when it is needed |

* **Only RCprobe**: you need the viewer, probecore and this repository. The commands under [Install](#install) set up all of it.
* **All three plugins**: [one block of commands](https://github.com/chloeyntu-byte/vl3d-probecore#everything-at-once) in the README of probecore.

## Install

Needed: Linux with git, Node.js 18 or later and Python 3.6 or later. The commands put [Layout 3D Viewer](https://github.com/chloeyntu-byte/layout-3d-viewer) (1.3.0 or later) and a
Python environment of its own into the current folder and start the viewer. Paste them into `bash` (type `bash` first if you use csh or tcsh); leave out the
`git clone` line and set `VL3D` to your `bin/vl3d` if you have the viewer already.

<!-- check: web rcprobe -->
```bash
git clone https://github.com/chloeyntu-byte/layout-3d-viewer
VL3D=$PWD/layout-3d-viewer/bin/vl3d
# a Python environment for the viewer and its plugins; any python3 from 3.6 on
python3 -m venv vl3d-python
PY=$PWD/vl3d-python/bin/python
$PY -m pip install --upgrade pip
$PY -m pip install --only-binary :all: numpy scipy "gdstk<1" ijson
$PY -m pip install git+https://github.com/chloeyntu-byte/vl3d-probecore git+https://github.com/chloeyntu-byte/vl3d-rcprobe
$VL3D plugins add "$($PY -m probecore plugins)"
# remember this Python, then start
$VL3D setup --python $PY --write
$VL3D web
```

* Later, start it with `layout-3d-viewer/bin/vl3d web`. In a new terminal `PY` is `$PWD/vl3d-python/bin/python` again.
* `--only-binary :all:` keeps pip from compiling numpy, which fails on CentOS 7 and other systems with an old compiler.
* **scipy** is optional: without it a large supply net takes a second or two longer, and the very largest (a resistance mesh of more than 120 000 cells, such as the supply of an array of a thousand units) get the reason instead of a resistance. **gdstk** and **ijson** are for the viewer: it opens GDSII and OASIS files and traces connections with them. RCprobe's command line reads such files with gdstk, too.
* To add Iprobe, `$PY -m pip install git+https://github.com/chloeyntu-byte/vl3d-iprobe`: it shows up by itself, and both share one backend process and one index of the layout.
* To update, repeat the line with `git+…` with `--upgrade --force-reinstall --no-deps`, and `git pull` in the viewer's folder.
* Something wrong? `$VL3D plugins doctor` checks the plugin and starts the backend once, `$PY -m probecore doctor` checks the Python side.

Open a layout and choose **Analysis ▾ → RCprobe**.

### Without internet access

On a computer with internet access, and with the same operating system and Python version:

<!-- check: collect rcprobe -->
```bash
mkdir vl3d-offline && cd vl3d-offline
git clone https://github.com/chloeyntu-byte/layout-3d-viewer
python3 -m venv collect
PY=$PWD/collect/bin/python
$PY -m pip install --upgrade pip
$PY -m pip download --only-binary :all: -d wheels pip numpy scipy "gdstk<1" ijson
$PY -m pip wheel --no-deps -w wheels git+https://github.com/chloeyntu-byte/vl3d-probecore git+https://github.com/chloeyntu-byte/vl3d-rcprobe
rm -rf collect
```

Copy the folder `vl3d-offline` over. There, in the folder that holds it:

<!-- check: offline rcprobe -->
```bash
cd vl3d-offline
VL3D=$PWD/layout-3d-viewer/bin/vl3d
python3 -m venv vl3d-python
PY=$PWD/vl3d-python/bin/python
$PY -m pip install --no-index --find-links wheels --upgrade pip
$PY -m pip install --no-index --find-links wheels numpy scipy "gdstk<1" ijson
$PY -m pip install --no-index --find-links wheels vl3d-rcprobe
$VL3D plugins add "$($PY -m probecore plugins)"
$VL3D setup --python $PY --write
$VL3D web
```

If you only have the source archives from the Releases pages of [vl3d-probecore](https://github.com/chloeyntu-byte/vl3d-probecore/releases) and [vl3d-rcprobe](https://github.com/chloeyntu-byte/vl3d-rcprobe/releases), unpack them and
install them with `$PY -m pip install --no-index --no-build-isolation ./vl3d-probecore-0.1.0 ./vl3d-rcprobe-0.1.0`, into a Python that already has the
other packages, setuptools and wheel.

## Without the viewer

With the Python from above (`$PY`), on the example layout of this repository:

<!-- check: run rcprobe -->
```bash
git clone https://github.com/chloeyntu-byte/vl3d-rcprobe
cd vl3d-rcprobe
$PY -m rcprobe r examples/demo-layout.json OUT --tech examples/generic.tech.json --from pin:OUT --to pin:G
$PY -m rcprobe table examples/demo-layout.json --tech examples/generic.tech.json
```

On your own layout, with the technology file from the section below and the netlist of the schematic:

```bash
$PY -m rcprobe table top.gds --tech tech.json --names top.cdl --kind both -o results    # nets.csv and couplings.csv, in the names of the schematic
$PY -m rcprobe compare old.gds new.gds --tech tech.json                                 # C, R and couplings, net by net
```

`$PY -m rcprobe ui examples/demo-layout.json --tech examples/generic.tech.json` opens the result window.

### Your process data

Layer thickness, conductivity and via resistance come from the viewer's layer profile. *Layers →
Technology…* in the viewer shows every value with its origin and lets you enter it by hand: thickness, heights and gaps, dielectrics, materials, what a layer is and
what a via connects. Results follow. What is
missing is replaced by textbook values and marked *assumed*. What a PDK ships with (EMX process files, ITF, ICT, the plain-text parts of xRC rules)
is converted by one command, `python -m probecore tech convert my.proc my_xrc.rules -o tech.json`; see [PORTING.md](https://github.com/chloeyntu-byte/vl3d-probecore/blob/main/docs/PORTING.md). With the rules file narrow lines
are at their width, thickness and resistivity on silicon, which is what makes C and R of a fine process accurate.

## Tests

```bash
$PY -m pip install --no-deps -e .                                # in a clone of this repository
PYTHON=$PY VL3D_ROOT=/path/to/layout-3d-viewer tests/run_all.sh
VL3D_ROOT=/path/to/layout-3d-viewer VL3D_PYTHON=$PY node tests/browser_integration.mjs
```

The browser test needs Chromium (`CHROMIUM_BIN`) and playwright-core (`PLAYWRIGHT_CORE`, its directory). The tests that need several plugins at once are in
[vl3d-probecore](https://github.com/chloeyntu-byte/vl3d-probecore#development).

`web/` is the plugin, `rcprobe/` its Python side, `tools/` holds generators and benchmarks. `web/kit/` is a copy of the viewer's UI kit for the result
window (`tools/sync_kit.mjs`).

## 中文说明

RCprobe 是 Layout 3D Viewer 的寄生插件，也可以当命令行工具或 Python 包用。画版图时就能看到一条 net 的 R 和 C、对谁、来自哪里。
**结果是用于版图迭代的快速估算，不是签核。** 代码里不认任何工艺、层名或单元名，工艺数据只在你自己的文件里。

* **Quick**：正在画的那条 net。输入名字或点一下，几秒内给出到器件的 R、总电容和最强的五个耦合，三维里连线标出位置；版图改动后自动更新这一条。
* **Full extraction**：点了才跑的全量抽取。每条 net 一行，列出总电容、对地、对衬底、耦合、最大攻击者，以及端口或驱动端到最远器件的 R（算不了就写明原因）；另一张表列出 net 对的耦合电容和最小间距。
  可查找、归类、导出 CSV/JSON，也可以从网表或 LVS 结果带入原理图的 net 名。点一行，三维里选中该 net 并按电容来源着色；任选两个端点算 R，看电阻耗在哪段线、哪组过孔。
* **Coupling neighbours**：选中 net 的最强邻居，各用一种颜色，并连线到耦合最强的位置；可按机理（面积、边缘、侧向）过滤。
* **命令行**：`rcprobe table top.gds …` 直接读 GDS/OASIS，一次写出两张表；`rcprobe compare old.gds new.gds …` 逐条 net 列出改版图后 C、R 和耦合变了多少。
* **独立窗口**：像抽取工具的结果浏览器，不开查看器也能用：
  `python -m rcprobe ui <版图.json.gz> --tech <工艺文件> --vl3d-home <layout-3d-viewer 目录>`。

输入只要版图。R 用每层二维片电阻网络加过孔阵列；C 由每条边处的截面组合而成，所用的二维场解按你的工艺叠层在第一次用到时现算。
多导体截面与场解相差 6% 以内（`tests/`）。与签核抽取相比（私有设计，0.1 fF 以上的 net）：65 nm 版图上每条 net 的总电容中位误差 1–10%，
多数版图至少 90% 的 net 在 ±15% 以内，两个短厚焊盘很多的振荡器核心是 77% 和 87%；三个 180 nm 小模块的中位误差是 5–20%。信号 net 从端口到器件的 R，工艺文件里有 PDK 的线宽、
电阻率、厚度表时中位误差从百分之几到 10%，没有这些表时最高 17%；电源、地和交叉耦合对管的节点可能差几十个百分点，地 net 可能差一倍以上。个别 net 差得更多，最高约 40%：压在叉指电容上的电源线、厚顶层焊盘、电容单元之间的短接线、1 Ω 以下的电阻。
其中一部分只是“算给谁”的口径不同，`--convention signoff` 按规则式抽取工具的口径计（上面两个核心都到 93%），但不是每条 net 都更准。已知偏差和原因见 [METHOD.md](docs/METHOD.md)。
每种工艺的第一张版图要多等几秒。约 20 万图形、2200 条 net 的版图，两张表共 73 s、内存 2.3 GB（16 核机器上单独跑一份）；几份一起跑会变慢，内存也会叠加。
导出寄生网表是实验功能，见 [PEX_MODEL.md](docs/PEX_MODEL.md)。

| | |
|---|---|
| ![全部 net 的表：总电容、R max、耦合、最大攻击者；选中的 net 按电容来源着色](docs/screenshots/full-extraction.webp) | ![一条 net 的耦合邻居，各一种颜色，在耦合最强处标出](docs/screenshots/neighbours.webp) |
| **Full extraction**：每条 net 一行，点一行在三维里着色 | **Coupling neighbours**：一条 net 的耦合邻居 |
| ![独立窗口：net 表，以及选中 net 的电容、邻居和电阻](docs/screenshots/window.webp) | ![从 pin 到最远器件的路径按电阻着色，标出电阻最大的走线和过孔](docs/screenshots/resistance.webp) |
| **独立窗口**，不开查看器也能用 | **电阻**：耗在哪段线、哪组过孔 |

图里用的是 Iprobe 插件自带的虚构版图 “LC oscillator with currents”。

### 在 VL3D 体系里的位置

![Layout 3D Viewer 是引擎，RCprobe、Iprobe、EMprobe 三个插件往上加分析功能；RCprobe 和 Iprobe 共用 Python 后端 probecore，EMprobe 只在浏览器里运行](docs/suite.svg)

| 仓库 | 是什么 |
|---|---|
| [layout-3d-viewer](https://github.com/chloeyntu-byte/layout-3d-viewer) | 引擎：打开、查找、剖切、显示版图，每个插件都需要它 |
| [vl3d-rcprobe](https://github.com/chloeyntu-byte/vl3d-rcprobe) | RCprobe：一条 net 有多少 R 和 C，对谁，来自哪里 |
| [vl3d-iprobe](https://github.com/chloeyntu-byte/vl3d-iprobe) | Iprobe：按仿真电流，哪段线、哪组过孔超过本层限值 |
| [vl3d-emprobe](https://github.com/chloeyntu-byte/vl3d-emprobe) | EMprobe：线圈的磁场影响到多远，线宽里有多少在导电 |
| [vl3d-probecore](https://github.com/chloeyntu-byte/vl3d-probecore) | RCprobe 和 Iprobe 共用的 Python 后端，用到时由查看器启动 |

* **只用 RCprobe**：需要查看器、probecore 和本仓库，下面“安装”里的命令会一起装好。
* **三个插件都装**：用 probecore 的 README 里的[一段命令](https://github.com/chloeyntu-byte/vl3d-probecore#everything-at-once)。

### 安装

需要 Linux、git、Node.js 18 以上、Python 3.6 以上。下面的命令把 [Layout 3D Viewer](https://github.com/chloeyntu-byte/layout-3d-viewer)（1.3.0 或更新）和一个独立的 Python 环境装在当前目录里，
然后启动查看器。整段粘贴到 `bash` 里执行（平时用 csh / tcsh 的先输入 `bash`）；已经有查看器的，去掉 `git clone` 那一行，把 `VL3D` 指到自己的 `bin/vl3d`。

<!-- check: web rcprobe -->
```bash
git clone https://github.com/chloeyntu-byte/layout-3d-viewer
VL3D=$PWD/layout-3d-viewer/bin/vl3d
# a Python environment for the viewer and its plugins; any python3 from 3.6 on
python3 -m venv vl3d-python
PY=$PWD/vl3d-python/bin/python
$PY -m pip install --upgrade pip
$PY -m pip install --only-binary :all: numpy scipy "gdstk<1" ijson
$PY -m pip install git+https://github.com/chloeyntu-byte/vl3d-probecore git+https://github.com/chloeyntu-byte/vl3d-rcprobe
$VL3D plugins add "$($PY -m probecore plugins)"
# remember this Python, then start
$VL3D setup --python $PY --write
$VL3D web
```

* 以后启动：`layout-3d-viewer/bin/vl3d web`。新开的终端里要重新设 `PY=$PWD/vl3d-python/bin/python`。
* `--only-binary :all:` 让 pip 不去编译 numpy；CentOS 7 这类编译器旧的系统上，编译会失败。
* **scipy** 可以不装：大的电源 net 的电阻会多花一两秒；特别大的（电阻网格超过 12 万个单元，例如上千单元阵列的电源）不给电阻，只写原因。
  **gdstk** 和 **ijson** 是给查看器用的：打开 GDSII / OASIS、追踪连接都要它们；RCprobe 的命令行直接读这两种文件时也用 gdstk。
* 以后加装 Iprobe：`$PY -m pip install git+https://github.com/chloeyntu-byte/vl3d-iprobe`，装完自动出现；两个插件共用一个后端进程和一份版图索引。
* 更新：把带 `git+…` 的那一行加上 `--upgrade --force-reinstall --no-deps` 再执行一次，并在查看器目录里 `git pull`。
* 出问题先跑 `$VL3D plugins doctor`（查插件并试启动后端）和 `$PY -m probecore doctor`（查 Python 环境）。

打开版图，在 **Analysis ▾ → RCprobe** 里选一个视图。换新工艺见 [PORTING.md](https://github.com/chloeyntu-byte/vl3d-probecore/blob/main/docs/PORTING.md)。

**不能联网的机器**：先在一台能联网、操作系统和 Python 版本都相同的机器上执行：

<!-- check: collect rcprobe -->
```bash
mkdir vl3d-offline && cd vl3d-offline
git clone https://github.com/chloeyntu-byte/layout-3d-viewer
python3 -m venv collect
PY=$PWD/collect/bin/python
$PY -m pip install --upgrade pip
$PY -m pip download --only-binary :all: -d wheels pip numpy scipy "gdstk<1" ijson
$PY -m pip wheel --no-deps -w wheels git+https://github.com/chloeyntu-byte/vl3d-probecore git+https://github.com/chloeyntu-byte/vl3d-rcprobe
rm -rf collect
```

把 `vl3d-offline` 整个目录拷过去，在放它的那个目录里执行：

<!-- check: offline rcprobe -->
```bash
cd vl3d-offline
VL3D=$PWD/layout-3d-viewer/bin/vl3d
python3 -m venv vl3d-python
PY=$PWD/vl3d-python/bin/python
$PY -m pip install --no-index --find-links wheels --upgrade pip
$PY -m pip install --no-index --find-links wheels numpy scipy "gdstk<1" ijson
$PY -m pip install --no-index --find-links wheels vl3d-rcprobe
$VL3D plugins add "$($PY -m probecore plugins)"
$VL3D setup --python $PY --write
$VL3D web
```

手上只有 [vl3d-probecore](https://github.com/chloeyntu-byte/vl3d-probecore/releases) 和 [vl3d-rcprobe](https://github.com/chloeyntu-byte/vl3d-rcprobe/releases) 的 Releases 源码压缩包时，解压后用
`$PY -m pip install --no-index --no-build-isolation ./vl3d-probecore-0.1.0 ./vl3d-rcprobe-0.1.0` 安装；那个 Python 里要已经有上面其他的包、setuptools 和 wheel。

## License

MIT
