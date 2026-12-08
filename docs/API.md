# HTTP 接口

| 方法 | 路径 | 响应 |
| --- | --- | --- |
| GET | /health | 数据库就绪状态与 WAL 模式 |
| GET | /v1/actions | 可执行的业务动作名 |
| POST | /v1/actions/{action} | 执行 JSON 对象并返回 result 及 replayed |
| GET | /v1/audit?limit=25 | 最近已提交动作，limit 可取 1–100 |

POST 请求使用 application/json 和固定 Content-Length，最多 256 KiB。错误返回
`{"error":{"code":"…","message":"…"}}`。400 表示请求格式错误，404 表示路由或动作
不存在，409 表示状态冲突，422 表示业务参数非法，503 表示暂时不可用。

只有明确声明可重放的动作才使用 Idempotency-Key。产生状态或凭证的写入动作（开架、推进时钟、草案暂存/发布、读者登记/撤销、问题归档、备卷准备/签发/撤回）均支持重放：同一键的同批并发重试只落一份结果并回传同一回执；业务读取始终重新读取状态或权限，不使用回执缓存。
审计接口只返回动作、时间和输入摘要。

`prepare-evidence-copy` 与 `issue-evidence-copy` 在结果中带 `disposition`：`outcome` 取
`original_certificate_retained`（沿用原证）、`certificate_renewed`（换发新证）或
`certificate_unavailable`（无法签发），并以 `renewal_required` 与 `trade_off` 写明未选路径的代价。
后台归卷（不改许可范围、不含检索词）保持决策指印不变，因此沿用原证；版次内容或撤稿规则改变决策、
或权限纪元变化时指印轮换，旧证明失效。
