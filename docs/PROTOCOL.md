# LAN Protocol Specification (v1)

SyncPulse 局域网直连协议包含两部分：UDP 自动发现与 HTTP `/api/v1` 数据传输。

## 1. UDP 自动发现（默认端口 `18766`）

- 传输方式：UDP 广播（`255.255.255.255`），每 3 秒发送一次。
- **安全约束**：发现包中**绝不包含**配对码（PIN/Token）。
- 报文格式（UTF-8 JSON）：

```json
{
  "magic": "SYNCPULSE_DISCOVER_V1",
  "device_id": "uuid4-hex",
  "device_name": "DESKTOP-XXXX",
  "port": 18765,
  "protocol_version": "1"
}
```

- 对端收到后记录发送方源 IP 作为 `PeerInfo.host`，忽略 `device_id` 与本机相同的包，超过 15 秒未收到心跳则过期移除。

## 2. HTTP 数据接口（默认端口 `18765`）

- 协议前缀：`/api/v1`
- 鉴权方式：所有接口均要求请求头 `X-SyncPulse-Token: <PIN>`，服务端使用 `hmac.compare_digest` 校验；不匹配返回 HTTP `401`。
- 编码约定：**所有文件路径一律通过 UTF-8 Query 参数或 JSON Body 传递**，严禁放入 HTTP Header。

| Method | Path | 说明 |
|---|---|---|
| `GET` | `/api/v1/health` | 校验连通性与 PIN，返回 `{ok, device_id, device_name, protocol_version}` |
| `GET` | `/api/v1/drives` | 返回对端磁盘列表与容量信息 |
| `GET` | `/api/v1/browse?path=...` | 浏览对端目录子项（`name, full_path, is_dir, size, mtime`） |
| `POST` | `/api/v1/scan` | JSON `{path, target_kind, ignore_patterns, compute_hash, selected_paths?}` → `ScanResult`（`selected_paths` 为可选相对路径列表，空/省略表示扫描全部） |
| `GET` | `/api/v1/hash?root=...&target_kind=...&rel_path=...` | 计算并返回指定文件 `{sha256}` |
| `GET` | `/api/v1/file?root=...&target_kind=...&rel_path=...` | 流式下载（1MB 分块） |
| `PUT` | `/api/v1/file?root=...&target_kind=...&rel_path=...&mtime=...` | 流式上传，临时文件原子替换并恢复 `mtime` |
| `POST` | `/api/v1/mkdir` | JSON `{root, target_kind, rel_path}` |
| `POST` | `/api/v1/delete` | JSON `{root, target_kind, rel_path, is_dir, policy}` → `{ok, note}` |
| `POST` | `/api/v1/move` | JSON `{root, target_kind, src_rel_path, dst_rel_path}` → `{ok}`（原地移动/重命名，拒绝覆盖已有不同文件返回 `409`，拦截 `..` 返回 `400`） |

## 3. 错误码

- `400`：参数非法或路径越界（阻止 `..` 路径逃逸）。
- `401`：缺少或错误的 `X-SyncPulse-Token`。
- `404`：目标文件或目录不存在。
- `403`：无权限访问目标路径。
- `500`：服务端 I/O 异常，响应 body 返回 `detail`。
