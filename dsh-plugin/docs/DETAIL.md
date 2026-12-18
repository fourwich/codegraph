# CodeGraph

在编程会话里直接问一处代码为什么这样写，也可以点击代码块上的 **为什么这样写？**，将问题加入当前草稿。CodeGraph 根据项目的 Git 历史、架构决策记录和变更日志提供原因与来源。

- 第一次查询会检查 CodeGraph CLI，缺少时可以确认安装到插件专用环境。
- 插件会自动索引当前项目，DSH 任务会显示建索引的阶段，并支持取消。
- 结果会标注直接依据、相关背景或暂无记录。遇到同名定义时，可以按文件和行号查询。

Open a coding session and ask why a line or symbol is written that way. The **Why?**
button adds a question about the code block to the current draft. CodeGraph prepares
the project index on the first query and shows the reason, alternatives and sources
recorded by the project. Progress and cancellation are available in the DSH job panel.

**Requirements** · DeepSeek Harness 0.3.0-rc.3 or later 0.3.x, CodeGraph 0.4+.
First-time CLI setup uses an isolated Python environment and needs a network connection.

[Installation and settings](../README.md)
