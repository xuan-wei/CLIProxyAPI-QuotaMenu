# QuotaMenu 稳定版更新发布

本流程面向 **Sparkle 2.10.1**，只发布完整应用 **ZIP**；不生成、不上传、不引用 delta（增量更新）包。`scripts/prepare_update.py` 只使用 Python 3.9+ 标准库，在本地准备发布文件，不联网、不调用 GitHub、不自动 commit/push，也不读取用户的账户、API key 或钥匙串。

## 客户端约定

客户端的 `SUFeedURL` 固定为：

```text
https://github.com/xuan-wei/CLIProxyAPI-QuotaMenu/releases/latest/download/appcast.xml
```

该地址指向 GitHub **最新稳定版** release 中名为 `appcast.xml` 的附件，而不是仓库文件或特定版本的 feed。不要用 draft 或 prerelease 作为生产更新源。

客户端还需内置对应的 `SUPublicEDKey`（Ed25519 公钥），并正确集成 Sparkle 2.10.1。更新签名与 Apple 代码签名/公证是不同步骤，不能相互替代。本脚本不会接入 Swift、设置 feed、公钥、生成密钥、执行签名或处理 Apple 公证。

**初版必须手动下载安装。** 没有集成 Sparkle 的旧版不会因为发布了 appcast 而自动获得更新。发布首个集成版本后，后续更新才可由已经安装该版本的客户端发现。

## 版本、归档及签名

1. 为每次稳定发布递增 `CFBundleVersion`，本流程要求其为正整数字符串（例如 `42`，不是 `042`）。`CFBundleShortVersionString` 为点分数字显示版本（例如 `1.2.3`，不带 `v`）。脚本只核对归档与输入一致，**不会联网检查旧版 build**；发布者必须确认 build 严格递增。
2. 完成 Release 构建以及所需的代码签名、公证/stapling 等操作。最终归档中应有顶层 `QuotaMenu.app`；读取的是构建产物中已展开变量的 `QuotaMenu.app/Contents/Info.plist`，而不是源码模板。其 `CFBundleIdentifier` 必须为 `com.quotamenu.app`，显示版本和 build 必须匹配发布参数。不要打包用户配置、日志、账户或凭据。
3. 用保留 macOS 应用结构和符号链接的工具创建完整 ZIP。例如：

   ```bash
   ditto -c -k --sequesterRsrc --keepParent \
     /absolute/path/QuotaMenu.app \
     /absolute/path/QuotaMenu-v1.2.3.zip
   ```

   不要把 `.app` 放在额外的外层目录中，不要用 DMG/PKG 代替 ZIP。脚本不会提取或执行归档内的应用，只读取 ZIP 元数据、Info.plist 和符号链接目标。正常的 framework 相对符号链接（目标不含 `..`）和 `__MACOSX` 元数据允许存在；路径穿越、绝对路径、重复/大小写冲突路径、包含父目录跳转的符号链接会被保守拒绝。
4. 使用 **同一 Sparkle 2.10.1 发行包**中的 `sign_update` 对**最终 ZIP 字节**签名。私钥保存在发布者的 **macOS 钥匙串**中，由 Sparkle 的签名工具访问；**不要导出私钥**，不要写入项目、脚本参数、环境示例、日志、CI artifact 或仓库。首次密钥创建和客户端公钥接入由维护者独立完成，本脚本不生成真实密钥。例如，在已配置好签名钥匙串的发布机器上：

   ```bash
   /absolute/path/to/Sparkle-2.10.1/bin/sign_update \
     --account com.quotamenu.app.sparkle \
     /absolute/path/QuotaMenu-v1.2.3.zip
   ```

   从工具结果中取 `sparkle:edSignature` 的 base64 **属性值本身**，不要把整段 XML 属性传给脚本。`sign_update` 可能要求通过其选项选择对应的钥匙串账户，请以该版本 `--help` 为准；不要改用导出私钥文件的方式。
5. **签名后绝对不要重新压缩、修改或重新签名包内应用**，否则原签名失效。ZIP 文件名可以改变，但内容字节必须保持原样。

## 本地准备 release 附件

在项目根目录运行，将下面的占位符替换为真正的公开签名值：

```bash
python3 -I scripts/prepare_update.py \
  --archive /absolute/path/QuotaMenu-v1.2.3.zip \
  --signature 'BASE64_ED25519_SIGNATURE_FROM_SIGN_UPDATE' \
  --version 1.2.3 \
  --build 42 \
  --output /absolute/path/new-release-directory \
  --repo xuan-wei/CLIProxyAPI-QuotaMenu
```

- `--archive`、`--signature`、`--version`、`--build` 必填。
- `--repo` 默认 `xuan-wei/CLIProxyAPI-QuotaMenu`，只接受 `owner/repository`，不接受 URL。
- `--output` 可省略，默认为当前目录下的 `release/vVERSION`，例如 `release/v1.2.3`。即使已有目录为空，也拒绝复用；已有文件、符号链接也不会被有意覆盖。重新准备时选择新的目录，人工确认旧内容后再处理旧目录。
- 先在输出父目录中的临时目录复制并校验归档，写好 feed 后通过同文件系统的目录 rename 一次性发布输出；校验/写入失败会清理临时文件，不留下半成品输出目录。必要的父目录可能保留。不要让多个进程同时写入同一个输出路径，也不要将输出放在其他进程可修改的不可信目录中。

成功后输出目录只有两个附件：

```text
new-release-directory/
  QuotaMenu-v1.2.3.zip
  appcast.xml
```

ZIP 是输入的逐字节副本，输出名称固定为 `QuotaMenu-vVERSION.zip`。feed 为标准 RSS 2.0，使用 `http://www.andymatuschak.org/xml-namespaces/sparkle` 命名空间，包含：

- item 级 `sparkle:version`（build）、`sparkle:shortVersionString` 和 `sparkle:minimumSystemVersion`（固定 `14.0`）。
- 一个完整包 enclosure：`type="application/octet-stream"`、真实 ZIP 字节数 `length` 和提供的 `sparkle:edSignature`。
- 不可变版本下载地址，例如：`https://github.com/xuan-wei/CLIProxyAPI-QuotaMenu/releases/download/v1.2.3/QuotaMenu-v1.2.3.zip`。
- 内联中文更新说明；没有 delta enclosure、delta 元数据或外部说明文件依赖。

脚本要求签名是规范 base64，解码后恰好 **64 字节**。这只是格式检查，**不是密码学验签**：脚本没有公钥输入，无法证明签名来自正确私钥或对应当前 ZIP。发布前必须使用正确钥匙串签名，并用配置了生产公钥的旧版客户端在受控条件下验证更新。脚本也不替代应用完整性、恶意代码、代码签名或公证检查，不遍历验证所有可执行文件内容。

## GitHub：先 draft，再发布稳定版

1. 创建 tag 对应 `vVERSION` 的 **Draft release**，例如 `v1.2.3`。tag、显示版本和 ZIP 文件名须完全一致。
2. **先在同一个 draft 中上传两个最终附件**：`QuotaMenu-vVERSION.zip` 和 `appcast.xml`。不要先公开 release 再补传 feed，不要把 feed 放到单独的 release。
3. 检查 draft 附件名称、数量、ZIP 大小及本地 feed 内容；确保 feed 中的 enclosure 指向此 release 的确切 tag 和文件名，而不是 `latest` ZIP URL。确认签名对应上传的字节。
4. 两个附件齐备后才 **Publish 稳定版**（不是 prerelease），并确认 GitHub 将它选为最新稳定 release。检查固定 `latest/download/appcast.xml` 实际返回本次 feed，以及 enclosure URL 可下载正确 ZIP；再在已经集成 Sparkle、公钥匹配的较低 build 客户端上验证更新。
5. **任何未来稳定 release 都必须同时携带 `appcast.xml` 和完整 ZIP**，即使该版没有修改更新逻辑。否则固定 `latest` feed 地址可能返回 404，已安装客户端会失去更新源。不要用更旧的 release 意外替换 latest，也不要覆盖已发布包来修复版本：修复时递增 build，重新打包、签名并发布新的稳定版。

脚本不会执行以上 GitHub 操作。Draft 可以避免把“缺少附件的 release”提前公开，但 GitHub 的 latest 切换、附件可见性及缓存不是由本地脚本保证的事务；发布后应立即核验。

## 当前客户端集成

- Sparkle 2.10.1 通过 Swift Package Manager 精确锁定，提交 `Package.resolved`。
- 更新签名钥匙串账户：`com.quotamenu.app.sparkle`。公钥已内置；私钥没有导出。
- 右键菜单与设置里的「检查更新…」调用 Sparkle 标准下载、验证、安装、重启窗口，不再跳转 GitHub 下载页。
- 自动检查默认关闭，用户可在设置中开启；静默自动安装和系统信息上报默认关闭。
- 当前 ad-hoc 签名没有 Team ID，需要 `com.apple.security.cs.disable-library-validation` 加载 Sparkle。它放宽进程动态库验证，不等于取消更新包的 Ed25519 校验。迁移到 Developer ID 对整个应用正确签名后应移除该 entitlement 并重新验收。
- 初始集成版本为 1.1.6（build 8）；1.1.5 及更早版本需要手动安装一次。公开发布前确保 ZIP 与 appcast 两个附件齐全，发布后核验线上 latest feed。

## 2026-12-07 本机验收记录

- Xcode 构建通过；29 个 Swift 回归测试、28 个发布脚本测试通过。
- 使用独立 bundle ID `com.quotamenu.updatefixture`、独立测试 App 和仅监听 `127.0.0.1` 的本机 feed，不访问正式站点配置或额度账号。
- 测试 App Build 1 发现 Build 2；点击 `Install Update` 完成完整 ZIP 下载与验证，再点击 `Install and Relaunch`。
- 验证原安装路径的 `CFBundleVersion` 已变为 `2`，自动重启后的窗口明确显示 Build 2。
- 对 1.1.6（build 8）真实发布 ZIP 使用专用钥匙串账户签名并验证成功；追加测试字节后的 ZIP 使用原签名验签失败。
- 验收证明本机 ad-hoc 测试应用可升级，不替代 Developer ID 公证、其他机器 Gatekeeper 行为或生产 HTTPS feed 上线验证。生产 feed 必须在发布后另行核验。

## 离线测试

```bash
python3 -I -B -m unittest discover -s scripts -p 'test_prepare_update.py' -v
```

测试只创建临时合成 ZIP/plist，使用明确的假签名，不访问网络、用户应用、账户或钥匙串。覆盖 RSS/命名空间/版本/大小/下载地址、逐字节复制、XML/binary plist、默认路径、非法输入、缺少或错误 bundle 元数据、危险 ZIP 路径、framework 符号链接、输出拒绝覆盖、失败清理与 CLI 错误。这些测试不证明真实发布包的 Ed25519 签名有效，也不替代 macOS 客户端安装与更新验收。
