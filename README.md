# 青禾社区展馆通廊值班服务

值班员按当天布置登记两口及固定通行方向。入口岗签发原单，出口岗凭单登记离廊。即使访客出入顺序不同，值班员也能逐单查欠件，等实际离廊齐备后闭场。下一班按原场号领取固定摘要。

## 运行

使用 Python 3.11 标准库，在项目根目录执行。

```sh
python3 -B check_project.py
python3 -B -m examples.workday --config examples/demo-config.json --requests examples/workday.json
python3 -B -m session.http_service --config examples/demo-config.json --data-dir .corridor --port 8180
```

`check_project.py` 由运行环境提供，执行 `tests` 包下的完整回归。也可以直接使用 `python3 -B -m unittest discover -s tests -t . -p 'test_*.py'`。演示使用测试临时目录和操作系统分配的本机端口，通过 HTTP 办单和查单，结束时清理。服务监听 `127.0.0.1`，数据目录下有 `entry.sqlite3` 和 `exit.sqlite3` 两份库。样例密钥公开，仅供演示。现场部署配置使用独立的至少 32 字节密钥，以 `ticket_key_hex` 保存，重开沿用原目录及原密钥。已有库在初始化时保留记录。

## HTTP 契约

POST 请求使用 JSON，闭场可提交空对象或空请求体。场号、口、请求号使用 1–64 个 ASCII 字母、数字、下划线或连字符。访客号为 1–128 个可打印字符，至少一位非空白。错误响应使用 `error` 字段，等待读取证据和列欠件的响应使用 `status` 字段。两个办理接口各自按场号和请求号认领首执。

| 方法与路径 | 请求 | 结果 |
| --- | --- | --- |
| `POST /sessions` | `session_id`、两个不同口组成的 `gates`、含 `entrance` 和 `exit` 的 `direction`。起止口须正好是这两个口 | 200 返回原配置和 `phase: open`。配置无效 400，场号已占用 409 |
| `POST /admissions` | `session_id`、`gate`、`request_id`、`visitor_id` | 200 返回 `request_id`、`ticket`、`proof`。未知场 404，错口、停办后首办或同号异参 409 |
| `POST /departures` | `session_id`、`gate`、`request_id`、原放行首执的 `proof` | 200 返回 `request_id`、`departure`。签发证明无效、错场、错口、同号异参或另号核销同一张单均返回 409 |
| `GET /sessions/{session_id}/pending` | 按场号查，无写入 | 200 返回 `session_id`、`status`、`paired`、`pending`。未知场 404，无法齐读 202 |
| `POST /sessions/{session_id}/close` | 按场号开始或续办终局闭场 | 齐备 200 并返回固定摘要，未知场 404，欠件 409 并返回欠件视图，无法齐读或提交 202 |
| `GET /sessions/{session_id}/summary` | 按场号领取归档 | 200 返回固定摘要，未知场或尚未归档 404 |
| `POST /sessions/{session_id}/reversal/{reversal_id}` | JSON 体仅含与开场同形的 `expected_direction`，开始或续办一次反向 | 格式非法 400，未知场 404，方向不符、同场另号、原号异参或闭场已先开始 409；已受理未办成 202，办成 200 |
| `GET /sessions/{session_id}/reversal/{reversal_id}` | 按原申请号只读查询 | 申请不存在 404，已受理未办成 202，办成 200；入口库不可用 503 |

放行 `ticket` 含 `session_id`、`ticket_id`、`visitor_id`、`entrance`、`exit`、`entry_sequence`。`proof` 是携带签发事实的字符串，由出口独立校验。离廊 `departure` 含 `session_id`、`ticket_id`、`exit`、`exit_sequence`。两个口端序次独立，从 1 起按实际首办分配。成功原请求同参复领原回执，不重新分配序次。普通办理或历史读取的本地库暂不可用时返回 503，可按原参数重试。

核对先取实际离廊，再取实际放行，按场号与通行号配对。`paired` 逐单给出通行号及两端整数序次，`pending` 列出尚欠实离的通行号。齐读有欠件时 `status` 为 `outstanding`，齐读全结时为 `ready`。两列表按入口数值序次排列。暂时缺证返回 `awaiting_evidence`，此时响应没有配对或欠件列表。闭场在取证前持久停止新首办，等待期间原号仍可复领，出口仍可凭原单离廊。闭场摘要含 `session_id`、`passage_count`、`lines`。每行附场内通行号、访客、起止口、两端序次和两端原回执，按入口数值序次排列。空场摘要计 0 单。

## 方向调转

一份场可凭 `POST /sessions/{session_id}/reversal/{reversal_id}` 办理一次相反方向，请求体 `expected_direction` 必须等于开场方向。受理即在原入口库持久停止旧向首发，旧出口库暂时不可用也不影响停发生效；两口库可读且旧向每张实发单都有确切实离后续办办成，响应在 `awaiting_clearance`（202）与 `reversed`（200）之间转换。同号同参复投、查单与续办返回同一结果。

两份 SQLite 始终属于各自所在的物理口：调转后原出口库成为反向入口，签发反向放行；原入口库成为反向出口，登记反向离廊。任一口在对口中失联时仍能维持本口已生效的决定，调转办成时会把旧向请求号镜像到对口，保证放行、离廊各自独立的请求号作用域在失联下仍按同参复领、异参 409 处理。场内通行号不复用，入口与出口序次各自跨两向接排。反向后的查欠与闭场合并两向真实通行单，闭场从当前入口停止首发，欠任一方向实离都不能归档。详见 [REVERSAL.md](REVERSAL.md)。

## 工作日样例

`examples/workday.json` 记录值班台的开场请求、入口岗放甲和丙的请求、出口岗的办理顺序及空场配置。演示用实际签发的凭据补齐离廊请求。

1. 值班员开东进西出的展场，确认场已开放。
2. 入口岗先放甲、后放丙，访客各持有一张原单。
3. 出口岗先登记丙离廊，丙带着入口序次 2、出口序次 1 结清。
4. 值班员查询，甲是唯一欠件。
5. 值班员试办闭场，收到甲欠件，新的入口首办已停止。
6. 出口岗凭原单登记甲离廊，出口序次为 2。
7. 值班员续办闭场，固定两单摘要，同时办妥一个空场摘要。
8. 下一班按原配置重开服务，领取这两份摘要并核对逐项原值。

回归夹具使用真实本机 HTTP 和两份测试 SQLite。它可以扣留请求体余段，在事务提交后丢弃指定响应，暂时移走指定口的测试数据库，或在恢复两库后重开同一部署。演示与回归出现断言失败时会非零退出。
