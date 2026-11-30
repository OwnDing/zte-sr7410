# 固定 SSH 依赖与对应源码

`ssh-deps-v1` 镜像的是本项目原来使用并完成设备验证的六个 Entware 原始 IPK；没有升级 Dropbear、glibc 或 GCC，也没有修改包内文件。原包哈希仍以 `entware.lock.json` 为准。

安装器使用固定 HTTPS 地址：

```text
https://github.com/OwnDing/zte-sr7410/releases/download/ssh-deps-v1/<filename>
```

该版本不使用 `latest`，不替换已发布的附件。发现错误或需要升级时创建新版本并重新验证。GitHub 托管不能保证永远可用；锁文件的 SHA256 和已验证的本地缓存仍是安装依据。

## 发布内容

- `dropbear_2025.89-1_aarch64-3.10.ipk`。
- `libc_2.27-12_aarch64-3.10.ipk`。
- `libgcc_8.4.0-12_aarch64-3.10.ipk`。
- `libssp_8.4.0-12_aarch64-3.10.ipk`。
- `librt_2.27-12_aarch64-3.10.ipk`。
- `libpthread_2.27-12_aarch64-3.10.ipk`。
- Dropbear 2025.89、glibc 2.27、GCC 8.4.0 的完整上游源码归档。
- 与原包 `SourceDateEpoch` 时期对应的 Entware 固定源码快照，包含包配方、工具链补丁和 `configs/aarch64-3.10.config`。
- 第三方完整许可文本、包及源码锁文件、`MANIFEST.json`、`SHA256SUMS`。

`sources.lock.json` 固定源码文件、版本、下载位置、大小和哈希。Dropbear、glibc、GCC 的源码哈希取自 Entware 固定配方；Entware 快照按完整 Git commit 固定并记录下载归档的 SHA256。GNU 镜像下载的内容必须与同一个上游哈希一致。

## 许可与修改

Dropbear 按其 MIT 类许可证以及随附 libtomcrypt、libtommath 许可分发。glibc 按归档内 LGPL-2.1-or-later 及 `LICENSES` 中相应文件的许可分发；GCC 运行库按源码中的 GPL 及 GCC Runtime Library Exception 分发。Entware 的 IPK 工具链元数据使用统一的 `GPL-3.0-with-GCC-exception` 标签，该标签不替代每个组件自己的许可。完整文本位于附件 `THIRD-PARTY-LICENSES.txt` 和各源码归档内。

本项目不修改 Release 中的原始 IPK。安装时仅对专用副本进行等长路径重定位，具体修改、预期原始哈希和命中次数完整公开在 `sr7410/runtime.py`。该代码和本项目路由器脚本仍由项目 MIT 许可证覆盖；MIT 不替代第三方许可。

如需修改第三方程序，可从本 Release 同时下载源码和 Entware 快照，在 Linux 构建环境按 Entware 构建说明使用 `configs/aarch64-3.10.config`，选择 `dropbear`、`libc`、`libgcc`、`libssp`、`librt`、`libpthread`。配方中的源码归档可放入 Entware 的 `dl/` 目录。新的构建应独立核查依赖、ELF、重定位和设备兼容性，不能假定与原包字节一致，也不能直接更新哈希后用于原安装器。

这些资料提供对应版本的源码、补丁、配置和修改方法；本项目没有声称已经从源码重现 Entware 二进制的逐字节构建。

## 维护者发布步骤

1. 从可信原包缓存准备六个 IPK，逐个与 `entware.lock.json` 的既有 SHA256 核对；不要从滚动仓库重新取同名文件后修改预期哈希。
2. 按 `sources.lock.json` 下载四份源码归档到 `.cache/ssh-sources`；校验大小和 SHA256。
3. 在仓库根目录运行 `python scripts/prepare_ssh_release.py`。该命令拒绝已有输出目录，只读取显式列出的公开文件，并验证 SSH 构建与源码许可证。输出为 Git 忽略的 `build/ssh-deps-v1`。
4. 人工检查附件清单、来源和许可后，创建 `ssh-deps-v1` Release，将输出目录中的文件作为附件上传；不要上传整个缓存目录、运行中的路由器目录或私有配置。
5. 发布后使用**空缓存**运行 `python scripts/build_ssh.py --cache-dir <new-empty-directory> --output <new-output-file>`，验证公网附件、所有包哈希和运行包构建；与旧缓存构建逐字节比较。
6. GitHub Actions 的 `ssh-download` 任务不恢复缓存，每次推送及每周都会验证这一下载与构建流程。

Release 不含原厂固件或测速组件，不含设备配置、主机密钥、用户公钥、节点状态、密码或 Auth Key。源码归档和 IPK 不提交到 Git 历史。
