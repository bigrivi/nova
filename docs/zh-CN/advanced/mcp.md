# MCP 接入

Nova 支持 Model Context Protocol（MCP），可以通过 MCP 服务连接外部工具和服务。

## 配置

在 **设置 → MCP** 里添加服务，可以在保存前先测试连接。测试会按你填的内容真的连一次，
报告这个服务提供了哪些工具，并且不写入任何配置；保存后立即生效。

同样的服务也可以直接手改 `~/.nova/config.json`：

### Stdio 传输（子进程）

```json
{
  "mcp_servers": {
    "drawio": {
      "command": "npx",
      "args": ["-y", "drawio-mcp-server"],
      "env": {
        "DRAWIO_WEBAPP_CACHE": "/path/to/cache"
      }
    }
  }
}
```

### HTTP 传输

```json
{
  "mcp_servers": {
    "my-server": {
      "url": "http://localhost:3000/mcp",
      "headers": {
        "Authorization": "Bearer token"
      },
      "timeout": 120
    }
  }
}
```

HTTP 传输是**每个请求一次 JSON-RPC POST、返回一个 JSON 响应**。它不是 SSE，也不是
streamable HTTP，并且不协商会话。

### 可选项

```json
{
  "mcp_prefix_tool_names": true,
  "mcp_non_prefixed_servers": ["my-server"]
}
```

* `mcp_prefix_tool_names`（默认 `true`）把服务的工具注册为
  `mcp__<服务名>__<工具名>`。关掉它会失去什么，见[工具命名](#tool-names)。
  填了非布尔值会退回默认值。
* `mcp_non_prefixed_servers` 让指定的服务不加前缀，其余服务仍照常加。填了非数组会被忽略。

### 密钥

`env` 的值和 `headers` **永远不会由接口返回**，只返回名字。重新填写会覆盖；
留空表示保留原值；删掉整行表示移除。

整个值恰好是 `{env:NAME}` 时，会在连接服务时从该环境变量读取；恰好是
`{file:path}` 时，会从该文件按 UTF-8 读取。相对 `file` 路径以 `NOVA_HOME`
（即 `config.json` 所在目录）为基准；`~` 和绝对路径同样可用。变量未设置或
文件不存在时解析为空串。因为只有整个值才会被展开，`Bearer` 前缀要放在变量
或文件内容里：

```json
{
  "mcp_servers": {
    "my-server": {
      "url": "http://localhost:3000/mcp",
      "headers": {
        "Authorization": "{env:MY_SERVER_TOKEN}"
      }
    },
    "local-agent": {
      "command": "my-agent",
      "env": {
        "API_KEY": "{file:secrets/api_key.txt}"
      }
    }
  }
}
```

```bash
export MY_SERVER_TOKEN="Bearer abc123"
```

## 工具命名 {#tool-names}

服务的工具注册为 `mcp__<服务名>__<工具名>`，**绝不会用服务自己给的那个裸名字**。
服务完全可以把工具叫 `edit`，而那不应该顶掉 Nova 自己的 `edit`。用双下划线是为了在
任意一边含下划线时，服务和工具的边界依然明确；`mcp__` 前缀则是模型认得的、表示"来自
MCP"的形状。

名字会被清洗成 `[A-Za-z0-9_-]`，并限制在 64 字符以内——因为更长的工具名会被提供方拒绝。
超长的名字会保留一段可读前缀，加上对完整原名的 12 位哈希，所以两个共享长前缀的名字
仍然区分得开。

因为名字带命名空间，`permissions.json` 里可以只针对某个服务，而不必列出它的每个工具：

```json
{
  "deny": ["mcp__github__*"],
  "ask": ["mcp__github__create_pull_request"]
}
```

去掉前缀时，清洗、长度限制和冲突处理**仍然生效**——被去掉的只是命名空间。服务的工具
仍然不会被分配到内置工具的名字上。

## 连接状态

列表里每个服务显示一个圆点：连上了是绿色，没连上是红色。连不上的服务会**连同原因一起
显示**，而不是直接消失——一个没有工具的服务没有别的症状，用户唯一能报告的只有"某个
工具昨天还好好的，今天不灵了"。

改完配置会重新测试所有服务，所以把停掉的服务重新起来、再动一下 MCP 设置，它就会回来。

## 作用域 {#scopes}

一个服务可以在三个文件里声明，形状相同，都是 `{"mcp_servers": {name: config}}`：

| 作用域     | 文件                                                          | 说明                                   |
|------------|---------------------------------------------------------------|----------------------------------------|
| `user`     | `~/.nova/config.json`（即 `$NOVA_HOME`）里的 `mcp_servers`    | 个人默认层。                           |
| `project`  | `<workspace>/.mcp.json`                                       | 进仓库、团队共享的层。                 |
| `local`    | `<nova-home>/projects/<slug>/mcp.json`                        | 只属于这台机器和这个工作区，永不入库。 |

优先级从低到高：插件、`user`、`project`、`local`。高层同名服务会**整份替换**
低层配置，三层不会逐字段合并。设置列表和 TUI 的 `/mcp` 界面会显示每个服务最终
赢下的作用域（`scope`）；信任门未开的 `project` 服务标为 `(not loaded)`，只显示、
永不连接。

`project` 层是克隆仓库唯一能植入的配置文件，因此有两道门：

* 只有 `~/.nova/config.json` 里写了 `"mcp_trust_project_servers": true`（默认
  `false`）才加载；未信任的 project 服务只显示，不会连接。
* 它的 `env`、`headers` 值——以及出现时的 OAuth `client_secret`——必须是整值的
  `{env:NAME}` 或 `{file:path}` 引用。字面量会把凭据发布给每个克隆这份仓库的人，
  所以违规的服务会被跳过并打一条警告。明文密钥请放到 `local` 层。

某一层文件损坏不会让 Nova 启动失败：该层被忽略并记一条警告，其余层照常生效。

## 远程服务的 OAuth {#oauth}

OAuth 只适用于 `http` 服务。Nova 从服务端的 `WWW-Authenticate` 挑战（RFC 9728
受保护资源元数据）发现授权服务器，找不到时退回签发方的 RFC 8414 well-known
文档——这是 MCP 规范的 OAuth 2.1，而不是 OpenID Connect 发现。

```json
{
  "mcp_servers": {
    "github": {
      "url": "https://mcp.example.com/mcp",
      "oauth": {
        "client_id": "...",
        "client_secret": "{env:GITHUB_MCP_CLIENT_SECRET}",
        "authorization_endpoint": "https://issuer.example/authorize",
        "token_endpoint": "https://issuer.example/token",
        "scopes": ["read", "write"]
      }
    }
  }
}
```

`oauth` 块是给"发现够不着"的签发方兜底的：填了 `authorization_endpoint` 和
`token_endpoint` 就照给的用；`client_id`/`client_secret`/`scopes` 会覆盖发现
的结果。密钥规则与其他位置一致——project 层里的 `client_secret` 必须是整值引用。

发起授权（设置 → MCP 里的 **Connect** 按钮，或在 TUI `/mcp` 界面选中服务后按
`a`）会调用 `POST /api/config/mcp/auth/start`，传 `{"name": ...}`；返回里带着
`authorization_url` 和 `expires_in`（600 秒）。客户端在浏览器里打开这个 URL，
签发方再重定向回 `GET /api/config/mcp/auth/callback?code=...&state=...`，Nova
换到令牌、存好后重新连接。这次待完成的尝试只在内存里存十分钟：重启丢掉它只
需要再点一次 Connect，不会丢令牌。随手或重播的回调也换不到令牌——只有本进程
这次发起时随机生成的 `state` 才被接受。

令牌存放在 `~/.nova/mcp-tokens.json`（即 `$NOVA_HOME/mcp-tokens.json`，权限
`0600`），与服务配置分开，轮换的 refresh token 不会改写 `config.json`。
`GET /api/config/mcp/auth/status` 报告每个已配置服务的令牌状态——`none`、
`valid`、`expired`——连同到期时间，**永不返回令牌本身**。**Clear**
（`POST /api/config/mcp/auth/clear`）会忘掉某个服务的令牌并在无令牌状态下重连；
对没有令牌的服务清除也是同样回答 `state: "none"` 的幂等操作。

## 工作原理

1. 所有 MCP 服务并行启动，每个握手有 10 秒超时
2. 每个工具都以带命名空间的名字注册，服务之间、服务与内置工具之间都不会冲突
3. 工具集**每条消息重建一次**，所以在设置里的改动会在任意会话的下一条消息生效；
   已经在进行中的那一轮仍用它开始时的工具
4. 配置里写明的 `allow` / `ask` / `deny` 照常生效；Nova **不会**为 MCP 工具自行
   生成审批弹窗（见安全模型）
5. 连不上的服务会带上原因上报，且不影响其他服务

## 协议

Nova 使用 MCP 协议版本 `2025-03-26`。支持以下操作：

- `initialize` ：服务握手
- `list_tools` ：发现工具 schema
- `call_tool` ：带参数调用工具
