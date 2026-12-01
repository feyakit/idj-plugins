# idj-plugins（feyakit 自建订阅源）

i短剧（iDuanJu / `idj1`）插件的**自建订阅源**：把上游官方订阅镜像过来，再加自己的插件/改动，
每天自动同步官方更新，客户端只需要订阅一个地址。

## 订阅地址（三套任选，内容一致）

| 通道 | 地址 | 说明 |
| :--- | :--- | :--- |
| GitHub Pages（推荐） | `https://feyakit.github.io/idj-plugins/subscription.json` | 全球 CDN，最稳 |
| jsDelivr | `https://cdn.jsdelivr.net/gh/feyakit/idj-plugins@main/subscription.json` | 国内访问友好，**有缓存延迟**（最长约 12 小时） |
| GitHub raw | `https://raw.githubusercontent.com/feyakit/idj-plugins/main/subscription.json` | 国内常被墙/限速，仅作备用 |

用法：i短剧 App → **我的 → 插件管理 → 添加订阅地址**，粘贴上面任意一条。

## 来源与授权（重要）

* 插件内容（`packages/*.idjplugin`、`upstream.json`）**全部来自上游**
  [my-name-is-alan/idj-plugins](https://github.com/my-name-is-alan/idj-plugins)（作者 alan / i短剧社区），
  本站只做镜像与合并，版权归各插件原作者（见每个插件 `manifest.author` 与上游 README 的致谢表）。
  其中 `packages/hp-*.idjplugin` 基于 [twobirdsfly/Hentai-Park](https://github.com/twobirdsfly/Hentai-Park)。
* 上游仓库**没有附任何开源许可证**，因此本仓不主张、也无法转授这些插件内容的权利，
  仅作个人/非商业的镜像分发。原作者或上游作者若要求下架、改名或修改署名，提 Issue 即可立即配合处理。
* 本仓自己写的部分（`scripts/`、`extra.json`、`own/`、`index.html`、workflow）以 MIT 授权。
* 含 `adult: true` 的插件导入后需在 App「我的 → 片源管理」解锁隐藏片源后才会显示。

## 同步机制

```
上游 subscription.json ──(每日 03:37 CST / 手动)──> upstream.json     官方原样副本（不手改）
上游 packages/*.idjplugin ────────────────────────> packages/        纯镜像（上游删了本地也删）
                              extra.json ─────────> subscription.json 合并产物（客户端只读它）
```

* `.github/workflows/sync.yml`：每天 `03:37`（北京时间）拉一次上游 + 手动 `workflow_dispatch`；
  有变化自动 commit 并 push（`contents: write`）。改 `extra.json`、`own/`、`scripts/` 也会触发重建。
  上游没变时**不产生空提交**（每天只是检查一次）。
* **最近一次内容同步时间**看 `upstream.meta.json` 的 `fetchedAt`（只在官方内容真的变了时才刷新），
  每次检查的结果见 Actions 里 `Sync upstream & rebuild subscription` 的运行记录。
* 脚本只用 Python 标准库，本地也能跑：

```bash
python3 scripts/sync-upstream.py        # 拉官方 subscription.json + packages/
python3 scripts/build-subscription.py   # 合并出 subscription.json
python3 scripts/build-subscription.py --check   # 只校验（id 重复 / manifest 缺失 / integrity 不符）
python3 scripts/verify-subscription.py   # 发布前自检门：清单版本必须与 packages/ own/ 里的包一致
```

## 目录约定

| 路径 | 作用 | 能不能手改 |
| :--- | :--- | :--- |
| `upstream.json` | 官方 subscription.json 原样副本 | ✗ 自动生成 |
| `upstream.meta.json` | 上次同步的来源/时间/哈希/条目数 | ✗ 自动生成 |
| `packages/` | 官方插件包镜像（`manifest` 用相对路径 `packages/x.idjplugin`） | ✗ 自动镜像 |
| `extra.json` | 我们自己新增的条目 / 对官方条目的覆盖 / 要隐藏的 id | ✓ **只改这个** |
| `own/` | 自己改过的插件包（不参与上游镜像，不会被覆盖） | ✓ |
| `subscription.json` | 合并产物，客户端订阅的就是它 | ✗ 由脚本生成 |

合并规则：按 `id` 去重；`extra.json` 里同 `id` 的条目**字段级覆盖**官方条目（写哪个字段覆盖哪个，
没写的沿用官方值）；`remove` 里的 `id` 会被剔除。新增条目按 `extra.json` 里的顺序排在官方条目之后。
订阅名固定为「i短剧插件订阅源（feyakit）」。

`extra.json` 可用字段（全部可选）：

```jsonc
{
  "name": "i短剧插件订阅源（feyakit）",   // 订阅显示名
  "plugins": [ /* 新增或覆盖的插件条目，同 id 覆盖官方 */ ],
  "remove": ["com.xxx.broken"],          // 要从订阅里剔除的 id
  "cms": [                               // 额外采集站（App 会一并导入为片源）
    {"key": "my_cms", "name": "某采集站", "api": "https://example.com/api.php/provide/vod", "adult": false}
  ]
}
```

客户端解析方式（App 源码 `state.rs::install_from_url` 实测）：订阅只要 `{name, plugins[], cms?}`，
每个条目读 `manifest`（或 `url`）并用**订阅地址**做 `Url::join`，所以 `manifest` 写相对路径即可；
`cms` 为空时本脚本不输出该键，形状与上游保持一致。

## 以后怎么加自己的插件

**情况 A：全新的插件**

1. 把 `xxx.idjplugin` 放到 `own/`（包内 `manifest.update.url` 指向本仓：
   `https://feyakit.github.io/idj-plugins/own/xxx.idjplugin`，`integrity.files` 要是真实 sha256）。
2. 在 `extra.json` 的 `plugins` 里加一条：

```json
{
  "id": "com.example.myplugin",
  "name": "我的插件",
  "version": "1.0.0",
  "type": "video",
  "adult": false,
  "description": "一句话说明",
  "manifest": "own/myplugin.idjplugin"
}
```

3. 提交到 `main`（或本地跑 `python3 scripts/build-subscription.py` 后一起提交），
   约 1 分钟后 Pages 生效，App「刷新订阅」即可看到。

**情况 B：改官方某个插件（例如修 missav 的站点验证）**

```bash
python3 scripts/fork-plugin.py missav   # 复制到 own/、改 update.url、重算 integrity、打印条目
```

它会把可直接粘贴的条目打印出来，贴进 `extra.json` 的 `plugins`（同 id 覆盖官方条目），然后改 `own/missav.idjplugin`
里的 `files["main.js"]`，重跑一次 `fork-plugin.py` 重算哈希即可。**只改 `own/`，别动 `packages/`**（会被同步覆盖）。

**情况 C：不想给某个官方插件 →** 把 id 加进 `extra.json` 的 `remove`。

## 风险与说明

* `packages/` 里全部是上游原样文件（包括 `update.url` 指向上游），所以官方插件照旧从上游更新，
  镜像不会拖慢版本；只有放进 `own/` 的才由本仓负责更新。
* jsDelivr 是按 `@main` 分支缓存的，刚同步完可能仍返回旧内容；要立刻见效用 Pages 或 raw。
