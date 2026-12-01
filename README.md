# 河湾广播剧排练返听服务

河湾社区广播剧社的领队用节目单和提示表安排一路返听，返听员按拍核对刻度、手调并记录听辨意见，教练按闭场号复领实际输出。实播记录逐条保留淡变出处、手调和停淡事实，便于课后对照当班情况。

## 运行

使用 Python 3.11 标准库。在项目根目录运行控制台提供的完整回归入口。

```sh
python3 -B check_project.py
python3 -B check_pause_pair.py baseline
python3 -B check_pause_pair.py feature
python3 -B -m tests.test_processes --demo
```

演示从 `examples/rehearsal.json` 读取输入，在两个真实环回 HTTP 进程中执行。临时库由演示清理。手动启动时，在两个终端分别运行以下命令。

```sh
python3 -B -m play.http --db playback.sqlite3 --port 8765
python3 -B -m planning.http --db control.sqlite3 --port 8766 --playback-url http://127.0.0.1:8765
```

服务只绑定 `127.0.0.1`。`--port 0` 可分配空闲端口，启动时在标准输出报告 JSON 地址。两端各有一个数据库文件；重开时传原库路径。`GET /health` 可查看服务是否就绪。

## 领队接口（控台）

POST 发送 UTF-8 JSON 对象，GET 使用下表所列查询参数。标识为非空字符串，`preview_id` 为正整数。同一场内按 `fade_id` 定位淡变，`stop_id` 在各端各自唯一。

| 请求 | 字段 | 返回 |
|---|---|---|
| `POST /seed` | `rehearsal_id` | 默认配置或当前配置。重复执行保留已保存的节目顺序和手调初值。 |
| `POST /config` | `rehearsal_id`, `segments`, `initial_level` | 保存开场前草稿。`segments` 为按上场顺序排列的 `{id,title}` 非空数组，段号唯一。 |
| `GET /config` | `rehearsal_id` | 当前保存的配置。 |
| `POST /open` | 与 `POST /config` 相同 | 固定开场参数并传给台端。同参返回原开场，换参或开场后再写草稿返回 409。 |
| `POST /preview` | `rehearsal_id`, `start_beat`, `end_beat`, `start_level`, `end_level` | `preview_id`、原参数 `curve` 和逐拍 `values`。校样独立保存，正式签发才交付实播。 |
| `GET /preview` | `rehearsal_id`, `preview_id` | 领取本场原校样。 |
| `POST /issue` | `rehearsal_id`, `preview_id`, `fade_id` | 具名签发材料及 `status`。同号同校样重送原材料，换校样返回 409。 |
| `POST /stop` | `rehearsal_id`, `fade_id`, `stop_id` | 已核实原停单或待查。复投原参数可续办或复领，换参返回 409。目标已有停单时用原号续办。 |
| `GET /stop` | `stop_id` | 查询已登记原单及台端首执。待查时此次查询只核回台端事实。 |
| `POST /pause-pair` | `rehearsal_id`, `pause_id`, `fade_ids` | 两拍联停。台端受理后固两条分项，详 PAUSE_PAIR.md。重投原请求复领。 |
| `GET /pause-pair` | `pause_id` | 按号核回联停首执；不首次受理。 |

开场和签发确认后分别返回 `status: open` 和 `status: issued`；无法确认交付时返回 202 和 `status: pending`，可原参重送。停单在首次投递前存入控台。台端失答或尚未接纳目标时，控台返回 202 和原单身份；待交付完成可复投原停单。确认返回 200，含 `status: confirmed`、`stop_id`、`rehearsal_id`、`fade_id`、原 `beat` 与该淡变实际冻结的 `contribution`。复领保持首执和实播条数。

## 返听与复盘接口（台端）

| 请求 | 字段 | 返回 |
|---|---|---|
| `POST /tick` | `rehearsal_id`, `beat` | 实播记录。每场从 1 开始，仅受理下一拍。 |
| `POST /adjust` | `rehearsal_id`, `level` | 受理的绝对手调值、`adjustment_id` 及 `effective_beat`。 |
| `POST /mark` | `rehearsal_id`, `beat`, `text` | 保存的 `note` 和原 `frame`。同拍的多条意见保留登记顺序。 |
| `GET /excerpt` | `rehearsal_id`, `start_beat`, `end_beat` | 起止均计入的实播 `frames`，按拍升序。 |
| `POST /close` | `rehearsal_id`, `close_id` | 固定 `opening` 和 `timeline`。同号同场复领原件，同号换场返回 409。 |
| `GET /read` | `close_id` | 领取原闭场快照。可给已出拍补记，再用新闭场号结册。 |

控台经台端的 `POST /opening` 交付开场配置，经 `POST /issue` 交付含 `rehearsal_id`、`fade_id`、`preview_id` 和 `curve` 的原签发。两个接口回传原接受材料。台端 `POST /stop` 办理原请求，`GET /stop?stop_id=…` 读取台端原首执。控台经台端的 `POST /pause-pair` 申请联停，`GET /pause-pair?pause_id=…` 按号核回。实播和停淡在台端各自使用同一个写事务边界。办停时读取首个未出拍，按签发计划计算目标在该拍的贡献并与首执一同保存。此后即使原签发再次到达，该目标也始终使用冻结值。其他淡变和台端手调继续按实际拍生效。

请求错误返回 JSON `error` 和 `message`。非法字段、节目清单、倒置校样或倒置摘录返回 400。未知配置、错场校样或目标、未实播标记及未知闭场号返回 404。冲突的原号、跳拍、倒拍、重复拍和缺少任一实播拍的摘录返回 409。取值仅接受整数拍和整数刻度，写入的整数须适合 SQLite 有符号 64 位整数范围。

## 刻度及样例

起止为 `s`、`e`，两端刻度为 `a`、`b` 时，覆盖拍 `t` 的刻度为 `a + (b - a) * (t - s) / (e - s)`。同拍起止取止值，覆盖区间外没有普通贡献。区间内零值保留签发出处。若停拍在目标覆盖区间外，冻结刻度为 0。精确值使用 `{numerator,denominator}`，约分且分母为正数。实播 `total` 是逐条 `contributions` 与 `manual_level` 之和；没有淡变时输出手调。同一未出拍有多条手调时采用最后受理值。`manual_source.adjustment_id` 为空表示采用开场初值。分项 `source` 记录 `plan` 或附原停单号和停拍的 `hold`。已出拍从原记录读取。

示例以「片头、桥边对白、尾声」开场，初始手调 1。A 在第 1 至 5 拍从 0 到 6，B 在第 2 至 6 拍从 2 到 6。第 1、2 拍实播为 1 和 9/2。在第 3 拍前手调至 2，实播为 8；随后停 A，原停拍为 4，原贡献为 9/2。第 4、5 拍为 21/2、23/2。第 4 拍的对白意见随原分项一起结册。代码以拍为时钟，使用相同输入和受理顺序可重复核对这些值。

控台由 `session` 和 `planning` 处理配置、校样、签发及核单。返听台由 `play` 决定出拍及冻结，`desk` 办理当地手调、听辨和摘录，`review` 保存及复领结册。完整回归以 HTTP 请求检查这条工作链，包括实际迟投、失答、两端重开和独立进程恢复。
