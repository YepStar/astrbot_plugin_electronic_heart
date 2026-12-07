# 冷月系联动

电子姬在标准 AstrBot 中使用插件钩子交付动作和台词。其他插件可独立安装。需要联动时，在相关插件支持页面核对其发布版本是否已接入电子姬接口。

- get_emotion_snapshot(persona_id) 返回当前人格的情绪和活动偏好。
- get_scene_context(persona_id) 返回可共享的当前场景。
- notify_external_activity(...) 按开始、更新与结束接收实际活动。
- 第三方平台可使用带版本和会话范围的排程与回执接口。浏览插件继续负责自己的许可窗口、配额及账号操作。
