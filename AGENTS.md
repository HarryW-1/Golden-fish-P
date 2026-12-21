# goldenfish (GF) 项目交付

用户要求每次交付程序改动时同步到 GitHub 仓库 `HarryW-1/Golden-fish-P`，提供可长期访问的项目链接。仅提交当前任务的程序、说明、合成示例和发行文件。项目名称统一写作 goldenfish，缩写为 GF。发布标题、描述和提交说明使用通用的更新措辞。禁止提交实际车源、截图、分享参数、账号、调试输出、设备信息和本地备份。

- 交付前检查远端和工作区，保留别人的提交。正常推送到 main，不强制覆盖远端。
- Windows 便携版程序变动时递增 VERSION，执行 `python3 build_usb.py` 重建 downloads，再运行 `python3 -m unittest`。更新器的兼容性和文件名单见 update.py。需要全量重装时写清楚原因。
- 将源码和 downloads 的更新一同推送。给新版本创建 GitHub Release，说明里用本次提交 SHA 对应的完整包地址。下载并检查远端文件后再报告成功。若发布环节失败，说明具体失败位置和仍然可用的下载地址。
- 给用户的常用下载链接使用 main 下的固定地址。保留本地用户的 platform-tools、runtime、input、output 和 update-backups。
