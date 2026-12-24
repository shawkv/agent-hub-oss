"""bugfix-agent — bugfix-pipeline 的 LangGraph 图化实现（v0.1，TL0）。

分层：
  state.py   PipelineState（唯一状态契约）
  tools.py   有界工具调用（tapd/gate-check/账本/lesson 校验），replay 可替换
  llm.py     GLM 分析节点客户端（只做分析，永不参与路由/放行）
  nodes.py   P0-P9 节点 + 3 个人工闸门 interrupt
  graph.py   主图构建（路由全部是代码）
  run.py     CLI：--ticket / --replay / --resume / --list
"""
