# 第三方来源与图片

本仓库的 MIT 许可证只覆盖本项目原创代码与文档，不替代第三方许可。

- zte-config-utility 作为固定 Git revision 的 Python 依赖安装，其实现与许可证保留在上游：[MIT LICENSE](https://github.com/mkst/zte-config-utility/blob/master/LICENSE)。
- Dropbear、glibc、GCC 运行库等最初来自 Entware；经过验证的六个原始 IPK 镜像在本项目固定的 `ssh-deps-v1` GitHub Release 中，未改动原包。固定版本、原包 SHA256 与下载位置在 entware.lock.json 中。Release 同时提供 Dropbear 2025.89、glibc 2.27、GCC 8.4.0 的源码、固定 Entware 配方/补丁/配置快照，以及完整第三方许可文本；来源和修改方法见 [SSH 第三方资料](third_party/ssh/README.md)。Dropbear 使用其 MIT 类许可；glibc 使用其 LGPL 等适用许可；GCC 运行库使用其 GPL 与运行库例外。各组件原有版权与许可继续适用。本项目不分发原厂固件或测速组件。
- telnetlib3、PyCryptodome、wcwidth 与 certifi 以固定版本 Python 依赖形式安装，按各自上游许可证使用。certifi 提供的 Mozilla CA 证书集会写入本地构建包；相关许可见 [certifi 上游](https://github.com/certifi/python-certifi)。
- Larktun 程序从其官方下载通道获取，版本、大小和 SHA256 位于 larktun.lock.json。仓库仅包含构建与安装脚本，不分发其程序二进制、账号、Auth Key 或节点身份。使用与再分发时应遵循 Larktun 的适用条款。
- docs/images/telnet-guide.png 是根据本文实测流程生成的 AI 辅助说明图，供本教程分享使用；路由器外观为示意，不作为官方产品图片或品牌背书。图中未使用真实设备截图、配置备份、用户密码、用户密钥或设备标识。

SR7410 型号的公开 Key / IV 是配置编解码参数，不是任何一台用户设备的登录凭据。
