# Orca Deskpet · GPT娘

[MIT + NO CLAUDE License（MITNC-1.0）](LICENSE) · [GPT娘 素材许可](ARTWORK.md)

整个 Linux 桌面只有一只 GPT娘。把她拖到任意屏幕，松手后她就留在那里。点她看 Orca 的待办，选答案，或给正在使用的 Bot 发消息。

<p align="center">
  <img src="docs/choices.png" width="31%" alt="Needs Me 选择题与其他输入">
  <img src="docs/inbox.png" width="31%" alt="本机 Bot 对话列表">
  <img src="docs/chat.png" width="31%" alt="在桌宠中给 Bot 发消息">
</p>

三张图来自内置演示。项目独立开发，使用本机 [Orca](https://github.com/stablyai/orca) 的 CLI 和桌面界面，与 Orca 和 OpenAI 均无官方隶属关系。

## 开始使用

目前支持 **Linux X11、GTK 3、Python 3.10+**。开发环境为 Linux Mint 22.1 Cinnamon 和 Orca IDE 1.4.314。透明效果需要窗口合成器。原生 Wayland、macOS 和 Windows 暂未验证。

在 Ubuntu 24.04 或 Linux Mint 22 上安装依赖，先用演示模式试用。演示模式不会连接 Orca。

```sh
sudo apt install git python3-gi python3-gi-cairo python3-cairo gir1.2-gtk-3.0 \
  gir1.2-atspi-2.0 at-spi2-core libglib2.0-bin python3-xlib wmctrl fonts-noto-cjk
git clone https://github.com/dongchenxie/orca-deskpet.git
cd orca-deskpet
./launch.sh --demo
```

右键角色，选择「退出 GPT娘」。打开 Orca IDE，确保它的 `orca-ide` 命令在 PATH 或 `~/bin` 里，然后运行以下命令。

```sh
./install.sh
./launch.sh
```

安装脚本只创建当前用户的应用菜单入口 **Orca Deskpet · GPT娘**。保留项目目录，移动目录后重新运行安装脚本。桌宠默认随本次进程运行，没有配置登录自启。桌宠已运行时再次启动可以唤出面板。用 `./uninstall.sh` 移除快捷入口，已装皮肤和偏好设置会保留。

## 在桌面操作

| 想做什么 | 如何操作 |
| --- | --- |
| 发消息 | 点角色 → 消息 → 选 Bot 的主对话或其他对话 → 输入文字 → 发送消息。右键也能直接进消息列表。 |
| 查新回复 | 有新回复时，角标计数会变化。点「查看消息」进入列表，带圆点的是桌宠里的未读会话。「查看最新回复」会读取该会话近期的最新一条助手消息。 |
| 回答 Needs Me | 选中选项，或选「其他…」输入答案。多选题可以组合选项和补充文字。完成所有题目后点「发送」。 |
| 处理权限和终端提示 | 点「去 Orca 确认」，在原窗口查看和处理。桌宠不会代批权限。 |
| 稍后再处理 | 「稍后提醒」延后这一项 10 分钟。右键可暂停全部弹窗 30 分钟。 |
| 调整外观 | 跨屏拖动角色，重新启动时会恢复上次位置。消息和待办卡片跟着角色显示。右键可选大小、视线跟随和形象。 |

### 消息与待办的区别

**消息**只列出本机已打开、会话 ID 与 Bot 归属能匹配的聊天。启动时先记录当前摘要，之后约每 14 秒检查变化，约每分钟重新查找对话。短时间内多条回复会合并，相同摘要可能不触发新提醒。新消息弹窗只显示数量。未读标记和草稿仅在本次进程中保留，不改 Orca 的已读状态。

点「发送消息」才调用 `orca-ide agent send`。发送前重新核对 Bot 和会话，繁忙的对话按 Orca 默认行为排队。「已接收」表示 Orca 接收了消息，Bot 可能仍在处理。输入框限 2,000 字符，开头为连字符的内容请到原界面发送。CLI 会短暂把消息文本放在本机进程参数中，请勿用此入口发送密钥。未知结果请先在 Orca 核对，桌宠不会自动重发。

**Needs Me** 来自本机工作区和 Bot 待办。正常情况下约每 6 秒检查工作区，每个 Bot 约每 25 秒检查一次。卡片会显示题目和选项，分享屏幕前可以暂停弹窗。带选项的 Bot 事项需要可用的 AT-SPI 才能在卡片上答题。点击发送后，桌宠会比对事项、版本、题目和选项，再通过 [Orca 原生答题表单](https://github.com/stablyai/orca/blob/v1.4.314/src/renderer/src/components/bots/items/BotItemQuickReplyRows.tsx) 提交并核对回执。原表单未显示时可能短暂唤起 Orca。若辅助服务暂时不可用，卡片保留原窗口入口。

**「其他」输入** 在部分 Linux 版 Orca 中无法通过辅助接口直接写入。此时桌宠使用 X11 的纯文本拖放把回答送到原题的空输入框，不占用剪贴板，也不模拟键盘输入。桌宠会核对目标窗口、输入框和写入后的内容。如果你正在拖动其他东西，请等拖动结束后再点「发送」。单题单选时，若原表单已有与本次回答完全一致的文字，桌宠会直接核对，不再重复填写。其他草稿不会被覆盖。

发送提示会标明事项编号。桌宠只会重复查询回执，不会自动重发。

- **未发送** 表示桌宠没有触发最终提交。若控件还在加载，同一版本的题目会保留你的选择和输入，可稍后重试。
- **未提交** 表示原表单已有草稿或选项状态无法核实。请回到 Orca 检查，桌宠不会覆盖草稿。
- **发送结果待确认** 表示可能已经提交。请先在 Orca 核对该事项的回复记录，避免重复发送。
- **已发送** 表示已核对原题和答案相符的回复记录。

桌宠只调用本地环境，不保存聊天记录，不需要单独配置 API 密钥。Bot 接到消息后的网络请求和操作遵循你的 Orca 配置。程序在 XDG 配置目录下的 `orca-gpt-pet/` 保存主窗口位置、缩放、视线偏好和皮肤选择。

## 给她换个形象

仓库附带 [orca-deskpet-skin 技能](skills/orca-deskpet-skin/SKILL.md)。它能根据文字或参考图制作 11 条动作、检查 74 个有效帧、生成预览并安装到本机。新形象需要支持透明输出的图像生成工具。已有透明图集时，校验和安装可以离线完成。

在仓库根目录执行以下命令安装到 Codex。若已安装同名技能，先检查已有目录。

```sh
sudo apt install python3-pil
mkdir -p ~/.codex/skills
test -e ~/.codex/skills/orca-deskpet-skin || cp -R skills/orca-deskpet-skin ~/.codex/skills/
```

重新打开 Codex 后可以直接说「请用 $orca-deskpet-skin 做一只戴黄色围巾的海獭，先看动画预览，确认后再启用」。

也可以直接使用脚本。下例假定已有 `otter.png` 图集。

```sh
skin=skills/orca-deskpet-skin/scripts/skin.py
/usr/bin/python3 "$skin" validate otter.png
/usr/bin/python3 "$skin" preview otter.png proof
/usr/bin/python3 "$skin" install otter.png otter --select
```

桌宠约两秒内加载新皮肤。右键「切换形象」随时换回 GPT娘，也可以运行 `/usr/bin/python3 "$skin" reset`。皮肤保存在 XDG 数据目录下的 `orca-deskpet/skins/`，默认在 `~/.local/share/` 下。

## 检查与许可

```sh
/usr/bin/python3 -B -m unittest -q
/usr/bin/python3 skills/orca-deskpet-skin/scripts/skin.py validate spritesheet.png
```

单元测试使用模拟数据。装有 `xvfb` 和 `xauth` 时，可运行 `/usr/bin/python3 -B checks/one_pet.py`，在隔离的虚拟桌面上验证跨屏拖动、卡片跟随和位置保存。演示模式可练习选项、消息和草稿切换。真实发送会影响实际工作，请核对收件人和题目。

代码、换肤技能和文字文档采用 [MIT + NO CLAUDE License（MITNC-1.0）](LICENSE)。这份[自定义许可](https://github.com/the-shop/mitnc)允许符合条件的用户使用、修改、分发和销售项目，分发时须保留版权声明、许可声明和第 2 条限制。

第 2 条排除 Anthropic、其关联方及条款列明的其他主体。独立用户仍可为自己的用途选择工具，但这不会授予 Anthropic 保留项目内容、用于训练或评估等权利。完整范围以 [LICENSE](LICENSE) 为准。

GPT娘 动画、图标和演示图单独授权，详见[素材说明](ARTWORK.md)。
