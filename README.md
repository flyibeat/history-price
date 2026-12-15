# 买价簿 · History Price

自托管的个人日用品历史比价账本。电脑、手机、平板使用同一个网站，购买记录保存在服务端 SQLite 数据库中，不依赖浏览器存储。Django 负责登录、持久化和全部计价；前端仅负责录入与展示。不抓取电商价格，无需购物账号，也没有公开注册。

## 怎么记、怎么比

- 首次进入的账号拥有**抽纸、卷纸、洗衣液、柔顺剂**四个可编辑品类，购买记录初始为空。账号之间账本隔离。
- **买前试算**不入账；只有明确保存实购才更新最低价和价格曲线。每种商品填分摊优惠和运费后的最终金额，不自动拆分混合订单。
- 品类只决定可选的包装信息样式，不限制比较单位；每笔实购明确选择计价单位并填写该单位的**本次总数量**。包数、抽数、净重等包装信息可选，保留在原单明细；新订单不会据此暗中推算别的单位。任意品类都能保存任意单位，例如抽纸按升计价，不评价搭配是否合理。渠道与活动可以自填。
- 默认比较单位和录入单位只由包装信息样式决定：按件为元/件，按总重量为元/千克，按包和抽数为元/抽，按瓶／袋净含量按包装标注取元/千克（千克、克）或元/升（升、毫升）。默认值只是初次打开的选中项，仍可随时改选任意单位（如元/百抽、元/斤、元/毫升），不限制保存或比较。
- 历史页单独选择比较单位；最低价、曲线和试算使用同一品类与筛选范围。同单位准确换算；百抽与抽、克与千克／斤各自换算，重量与容量按 **1 千克 ≈ 1 升，1 克 ≈ 1 毫升** 近似换算并标“估算”。包、卷、件、瓶（袋）之间不凭品类或包装名称推断比例。当前单位无法换算的订单仍显示购买日期、原单位、原数量、原规格和实付，但不显示该单位单价、不参加最低价或曲线；没有可比实购时不补零画点。
- 旧订单升级时保留已填写的包数、抽数、重量或瓶数作为**该笔订单**的补充换算依据；仅当编辑这笔订单的计价单位、数量或包装信息时清除其旧依据，避免错配。新订单只使用明确填写的单位和总数量。
- 改名不迁移记录。移除品类保留只读历史，可恢复。彻底删除只对已移除品类开放：零笔实购二次确认；有实购须核对笔数、逐字输入品类名并确认。删除最后一个品类不会重新生成默认品类。
- 选中明细可修改或删除单笔购买；两台设备同时编辑同一笔时，旧版本不能覆盖新版本。同一次保存重试不会重复记账。

## Windows 免安装便携版

从 [最新发行版](https://github.com/flyibeat/history-price/releases/latest) 下载 **[PriceBook.exe（Windows x64）](https://github.com/flyibeat/history-price/releases/latest/download/PriceBook.exe)**，不用下载源码压缩包。正式版本标签（如 `v0.1.0`）会触发 GitHub 的 Windows 构建；测试和成品验收通过后才发布 EXE，其 SHA-256 见发行说明。普通分支推送不发版。发行版功能以对应版本说明为准；尚未构建、发布的本地源码改动不会自动进入下载件。

把 `PriceBook.exe` 放进一个固定且可写的文件夹，直接双击，保持窗口运行。按窗口显示的地址打开浏览器；全新实例默认 `http://127.0.0.1:8765/`。不需要在运行机器上安装 Python、配置环境变量、建库或注册系统服务。只能让同一个实例运行一次；关闭窗口即停止。

- 首次启动自动创建 EXE 同级的 `data/`：`config.toml` 控制监听地址、端口及可选的反代信任设置，`ledger.sqlite3` 是数据库，`secret.key` 是实例签名文件。`logs/backend.log` 记录启动问题。工作目录改变不会把账本切换到别处。
- 首次打开网页，复制本地 `data/首次设置码.txt` 的设置码，创建自己的首个管理员。没有默认账号或默认密码。完成后初始化入口关闭，设置码失效；已有用户的旧库不会开放首开认领。
- 管理员登录后从 **账户管理 → 创建子账户** 开户。普通账户没有此权限，账本继续按账号隔离；没有公开注册。
- 更换端口前先退出程序，修改 `data/config.toml` 的 `port` 后重新双击。端口冲突、配置错误或已建实例缺少数据库时会报错，不会转去别的位置默默建空账本。
- **旧版单域名模式**：走 HTTPS 反向代理时先退出程序，再把 `data/config.toml` 的 `public_origin` 填成浏览器地址栏里的 HTTPS 来源，即 `https://域名` 或 `https://域名:外部端口`，不含路径、账号或通配符；纯本机使用留空 `""`。代理须保留外部 Host，并覆盖 `X-Forwarded-Proto: https`。
- 停程序后请备份或搬运**整个 data 目录**，并限制其读取权限（尤其设置码、密钥及数据库）。更新时用新版替换程序，保留 data；已建数据库有待应用迁移时，会先写入 `data/backups/` 的新备份。不要使用高权限账号运行来绕过目录权限问题。

仅在开发机生成单文件：在项目虚拟环境安装 `requirements-build.txt`，运行 `python tools/build_portable.py`。输出 `dist/PriceBook.exe`；构建仅取运行文件白名单，不打入用户数据。 构建后可在同一环境运行 `python tools/audit_portable.py dist/PriceBook.exe` 核对真实归档；独立浏览器成品验收入口为 `tools/portable_smoke.py --exe dist/PriceBook.exe`，可通过 `--browser` 选择本机 Chromium/Edge。验收会在隔离目录创建并清理测试账号，不改正式账本。

### 便携版：内网 IP 直连和 Lucky 多域名同时使用

本节从 **v0.2.0** 起适用；v0.1.0 不识别新键，不能只换配置。首次运行生成的配置包含逐行注释的多台代理、IPv4 和 IPv6 网段示例；只需去掉所需地址行开头的 `#`，全部保留注释即不信任任何代理。可用 `PriceBook.exe --version` 核对程序版本。停程序后编辑 EXE 同目录下的 `data/config.toml`，再启动一次。老实例不会被覆盖配置，新键可自行补入；选用新模式时把原有的 `public_origin` 改为空字符串。以下地址仅作示例，换成你服务器网卡的实际地址：

~~~toml
port = 8765
listen_host = "192.0.2.10"          # 后台服务器的内网 IP，不是客户端 IP
trusted_proxies = ["127.0.0.1"]    # 同机 Lucky 通过 127.0.0.1 回源
public_origin = ""
~~~

- **直连。** 浏览器打开 `http://服务器内网IP:8765/`；程序同时保留 `http://127.0.0.1:8765/`。本机使用且不想开放内网时，`listen_host` 保持 `127.0.0.1`。额外监听必须指定实际的本地 IPv4 或 IPv6，不是所有网卡通配地址。所有网络可达的客户端都可以直连 IP 或本机 localhost，不设客户端来源白名单；访问账本仍要登录。HTTP 不加密密码和账本，仅限可信内网或已加密的隧道，不要把后台端口转发到公网。本程序不替你改防火墙。
- **两个 HTTPS 域名，不填两个网址。** 在 Lucky 中让两个允许的域名分别指向同一个后台；不要使用接收任意域名的兜底路由。Lucky 终止 HTTPS，保留浏览器的原始 `Host`（含非默认公网端口），并由 Lucky **覆盖** `X-Forwarded-Proto: https`；不要透传客户端自报的转发头。外网端口不必与 `port` 相同。每个域名在原地址登录、提交；两者使用同一实例数据，但不共享浏览器登录状态。
- **只列代理，不列访问者。** 远端 Lucky 回源时选后台实际监听的内网 IP，将 `trusted_proxies` 换成后台看到的最近一跳，例如 `["192.0.2.8"]`。支持多个精确 IPv4/IPv6 或 CIDR 网络地址（如 `"2001:db8:10::/64"`）；网段内每台设备都将有代理权限，优先单个 IP，不支持信任所有地址。若存在容器或地址转换，以**实际建立连接的对端地址**为准。普通直连不需要加入这里。未信任对端传来的转发信息不采信；不从 `X-Forwarded-For` 认代理。
- **只想直连或保留旧方式。** 只想内网直连：填本机内网 `listen_host`，保持 `trusted_proxies = []` 和 `public_origin = ""`。旧配置只有 `port` 和非空 `public_origin` 时仍保留原有回环监听、固定 HTTPS 来源与安全 Cookie；不与新模式混用。

开发者可用 `python tools/network_smoke.py --exe dist/PriceBook.exe --browser <Edge程序路径>` 验收 HTTP 直连、双 HTTPS 域名登录与相互可见的购买记录，并切回旧配置验证。此验收额外需要 OpenSSL 命令行（可用 `--openssl` 指定）；仅使用回环测试代理、一次性证书和临时账本，不改系统证书、DNS 或防火墙。最终用户运行 EXE 不需要这些工具。

## Windows 本地启动（源码）

以下在 **PowerShell、仓库根目录**执行。需要 Python（本项目使用 Python 3.14 测试），不需要 Node 或额外数据库服务。可先在本机完成验证，再部署到 Windows Server。

~~~powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe init_instance.py
.\.venv\Scripts\python.exe manage.py migrate --noinput
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe serve.py
~~~

根据交互提示设置账号和强密码；没有默认账号或密码。打开 <http://127.0.0.1:8765/> 登录。停止进程、重新运行最后一条命令后账本仍保留。程序只监听本机回环地址，不将数据库或目录提供给浏览器。不要把 Django 开发服务器当作公网服务。

### 实例目录和环境变量

| 名称 | 用途 |
|---|---|
| PRICEBOOK_DATA_DIR | 存储数据库 ledger.sqlite3 与签名文件 secret.key。默认仓库下的 .local；长期部署建议显式指向仓库之外、仅服务账号可读写的专用目录。**先选目录，再执行初始化和迁移。** |
| PRICEBOOK_PORT | Waitress 本机监听端口，默认 8765。 |
| PRICEBOOK_PUBLIC_ORIGIN | 外部 HTTPS 来源，只填协议、域名及可选端口，不含路径。例如 https://price.example.invalid（占位示例）。留空仅用于本机 HTTP 验收。 |
| PRICEBOOK_SECRET_KEY | 可选，从服务的机密管理配置提供；否则使用实例签名文件。不要把值写入仓库或公开启动脚本。 |

初始化不会覆盖已有签名文件。Windows 上请为数据目录和备份设置 NTFS 权限，只给服务账号与备份管理员必要访问。

## Windows Server 与 Lucky（源码单域名模式）

1. 为本实例选择数据目录、回环端口和独立域名。把上述环境变量配置给**实际运行后台的进程／服务账号**；当前 PowerShell 的变量不会自动传给后来创建的系统服务。
2. 安装依赖、初始化、迁移并建立账号。使用能够托管控制台程序的服务管理器（如已有的 Windows 服务包装器），程序选本项目虚拟环境中的 python.exe，参数为 serve.py 的绝对路径，工作目录为仓库根。不要把普通 Python 脚本直接注册为原生 Windows 服务程序。
3. Lucky 为比价域名终止 HTTPS，反向代理到同机回环地址和所选端口。保留外部 Host，并由代理**覆盖** X-Forwarded-Proto 为 https；不要透传客户端自报的协议头，不开放后台端口给公网。正式模式启用安全 Cookie 和 HTTPS 跳转。如反复跳转，核对协议头与域名，而不是关闭保护。
4. 在原域名验证：未登录看不到历史和导出；登录后记一笔，在第二台设备登录同一账号可见；重启后台后记录仍在。无需改其他站点。本仓库不包含真实域名、账号、证书或 Lucky 配置。

生产检查可运行 `python manage.py check --deploy`。应用不预设 HSTS（浏览器强制 HTTPS 的有效期），因此可能保留 `security.W004` 提醒。应先验证真实域名、证书和续期，再按自己的域名策略在 Lucky 的 HTTPS 响应上配置；不要未验证就启用子域覆盖或预加载。

## 导出、备份与恢复

页面上方“导出”下载**当前账号全部实购**的 UTF-8 CSV（含已移除品类），保留原包装、金额、当笔计价单位、总数量与当笔单价。CSV 用于看表，不是可恢复完整实例的备份。

完整数据库快照使用 SQLite 备份接口，带完整性、外键和应用表检查，目标必须是不存在的新文件：

~~~powershell
New-Item -ItemType Directory -Force backups
.\.venv\Scripts\python.exe manage.py backup_book backups\book-snapshot.sqlite3
~~~

备份中含账号、密码哈希、会话及全部账本，按私密数据存放。签名文件与服务环境变量需**另行安全备份**，不要放 GitHub。

**恢复到新目录，避免覆盖现场**：先停止该实例写入，保留原数据目录和当前备份。选择一个新目录，运行：

~~~powershell
New-Item -ItemType Directory -Force restore-check
.\.venv\Scripts\python.exe manage.py restore_book backups\book-snapshot.sqlite3 restore-check\ledger.sqlite3
$env:PRICEBOOK_DATA_DIR = (Resolve-Path restore-check).Path
.\.venv\Scripts\python.exe init_instance.py
.\.venv\Scripts\python.exe manage.py migrate --noinput
.\.venv\Scripts\python.exe serve.py
~~~

使用只来自自有实例的可信备份。新签名密钥使旧登录会话失效，需要重新登录；也可按自己的密钥管理流程恢复原密钥。核对账号、品类、笔数和一笔已知最低价，再让正式服务指向已验证的恢复目录。恢复命令拒绝覆盖现有文件或直接替换运行库。

## 开发验证

~~~powershell
.\.venv\Scripts\python.exe manage.py test book --noinput
python tools/unit_migration_smoke.py .venv/Scripts/python.exe
~~~

测试使用独立数据库。覆盖任意品类单位、旧订单迁移及换算依据、重量容量估算、不可比订单保留、零价、筛选、试算与保存、重复提交、编辑冲突、归档与清除、登录和账号隔离、CSV 及快照恢复。示例数字只用于测试，不会写入新用户的账本。前端无构建步骤、无外部 CDN。

### 可选：独立浏览器端到端验收

在装有 Python Playwright 的开发环境运行以下命令；应用服务仍使用项目虚拟环境。可通过 --browser 指定已有 Edge/Chromium 的程序路径；省略时须已为该 Playwright 环境安装 Chromium。浏览器测试库不是运行网站的依赖。

~~~powershell
python tools/browser_smoke.py --app-python .venv/Scripts/python.exe --browser (Join-Path ${env:ProgramFiles(x86)} 'Microsoft/Edge/Application/msedge.exe')
~~~

脚本仅使用自己创建的临时实例、随机口令和临时浏览器，不读取现有会话。它从登录页开始，检查任意单位记账、不可比明细、日期与渠道输入框在窄屏自动换行、试算、筛选、导出、重启持久化、第二个登录上下文、两级删除和备份恢复；最后在本机模拟代理传入的 HTTPS 协议头。代理头验证不是对用户实际域名或业务机的上线验收。
