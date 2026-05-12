# Agent Mesh 优化路线图与测试指南

> 目标：成为 GitHub 高星的企业级 Vibe Coding 团队协作工具

---

## 一、现状评估（截至 2026-05-11）

### 已完成
- [x] Git 仓库扫描 → 提取 commit、人员、问题-方案对
- [x] 语义搜索引擎（TF-IDF + 可选 API embedding）
- [x] 知识图谱（人员-提交-知识条目）
- [x] 代理间消息通信（send/broadcast/notify/inbox）
- [x] CLI 工具（8 个子命令）
- [x] REST API 骨架（FastAPI）
- [x] 19 个单元测试全部通过

### 核心缺陷（阻碍高星的关键）
1. **没有实时监听** — 只能手动 scan，不能自动感知代码变化
2. **没有真正的 Agent 循环** — agent/core.py 是空壳
3. **没有 GitHub 集成** — 无法与 PR/Issue/Webhook 联动
4. **没有 Docker 化** — 部署门槛高
5. **没有演示/Demo** — 别人看不到效果
6. **README 缺少截图和 GIF** — 第一印象差

---

## 二、优化路线图（按优先级分 4 个阶段）

### 阶段 1：让核心功能真正可用（1-2 周）

#### 1.1 增量扫描 + 文件监听
**为什么：** 现在只能全量扫描，大仓库太慢。
**做法：**
- 记录上次扫描的 commit hash，只扫增量
- 用 watchdog 监听 .git 目录变化，自动触发增量扫描
- 新增命令：`agent-mesh watch /path/to/repo`

**测试方法：**
```bash
# 1. 全量扫描
agent-mesh scan ./my-repo

# 2. 做一次新 commit
cd my-repo && echo "test" >> file.txt && git add . && git commit -m "test"

# 3. 增量扫描应该只处理 1 个新 commit
agent-mesh scan ./my-repo
# 验证：输出 "Commits Processed: 1"（不是全部重新扫）

# 4. 自动监听模式
agent-mesh watch ./my-repo
# 验证：在另一个终端做 commit，监听终端自动输出扫描结果
```

#### 1.2 扫描质量提升
**为什么：** 现在的 commit 解析太粗糙，很多知识没提取出来。
**做法：**
- 解析 commit body（不只是第一行）
- 识别 PR merge commit，提取 PR 标题和描述
- 提取代码变更中的函数/类名（用 AST 解析）
- 识别 "revert" commit，自动回滚知识

**测试方法：**
```bash
# 创建测试仓库，包含各种 commit 格式
mkdir test-repo && cd test-repo && git init

# 标准 conventional commit
git commit -m "feat(auth): add JWT support"

# 多行 commit
git commit -m "fix: timeout issue

The connection pool was not properly configured.
Changed max_connections from 10 to 50.
Fixes #123"

# Merge commit
git merge feature-branch --no-ff -m "Merge feature-branch: add user dashboard"

# 扫描并检查知识提取
agent-mesh scan .
agent-mesh search "JWT authentication"
# 验证：应该能找到 feat(auth) commit

agent-mesh search "timeout connection pool"
# 验证：应该能找到 fix commit 的完整描述
```

#### 1.3 Web UI Dashboard
**为什么：** CLI 对普通用户不友好，需要可视化界面。
**做法：**
- 用 React/Vue 或简单的 Jinja2 模板
- 展示：知识图谱可视化、搜索界面、人员-技能矩阵
- 新增命令：`agent-mesh dashboard --port 8080`

**测试方法：**
```bash
agent-mesh dashboard --port 8080
# 浏览器打开 http://localhost:8080
# 验证：
# 1. 能看到已扫描的仓库统计
# 2. 搜索框能正常搜索
# 3. 人员列表显示专家标签
```

---

### 阶段 2：GitHub 深度集成（2-3 周）

#### 2.1 GitHub Webhook 支持
**为什么：** 这是与 Vibe Coding 工作流打通的关键。
**做法：**
- 接收 push event → 自动增量扫描
- 接收 PR event → 自动分析变更影响，评论到 PR
- 接收 issue event → 自动搜索相关历史

**测试方法：**
```bash
# 1. 启动服务
agent-mesh serve --port 8100

# 2. 模拟 GitHub webhook（不需要真正配 GitHub）
curl -X POST http://localhost:8100/webhook/github \
  -H "Content-Type: application/json" \
  -H "X-GitHub-Event: push" \
  -d '{
    "ref": "refs/heads/main",
    "repository": {"full_name": "team/project"},
    "commits": [{
      "id": "abc123",
      "message": "feat: add rate limiting",
      "author": {"name": "Alice", "email": "alice@example.com"},
      "added": ["src/rate_limiter.py"],
      "modified": []
    }]
  }'

# 3. 验证：新 commit 已入库
agent-mesh search "rate limiting"
# 应该能找到这个 commit
```

#### 2.2 PR 影响分析 Bot
**为什么：** 这是最有价值的差异化功能。
**做法：**
- PR 创建时，分析改动的文件
- 查找知识图谱中谁曾经改过这些文件
- 自动评论："这个 PR 影响了 Bob 的前端集成和 Carol 的测试"

**测试方法：**
```bash
# 模拟 PR webhook
curl -X POST http://localhost:8100/webhook/github \
  -H "Content-Type: application/json" \
  -H "X-GitHub-Event: pull_request" \
  -d '{
    "action": "opened",
    "pull_request": {
      "number": 42,
      "title": "Refactor user service API",
      "changed_files": ["src/user_service/api.py", "src/user_service/models.py"]
    }
  }'

# 验证：API 返回影响分析结果
# 应该包含 "这些文件被以下人员修改过: ..."
```

#### 2.3 GitHub App（一键安装）
**为什么：** 降低使用门槛，用户不用自己部署。
**做法：**
- 创建 GitHub App
- 实现 OAuth 安装流程
- 提供托管版本（可选）

---

### 阶段 3：Agent 智能化（3-4 周）

#### 3.1 真正的 Agent 循环
**为什么：** 现在 agent 是空壳，需要让它能自主工作。
**做法：**
- Agent 定期轮询 inbox
- 收到消息后自动分析并回复
- 能主动发现潜在冲突并通知

**测试方法：**
```bash
# 启动两个 agent
agent-mesh agent start --name alice &
agent-mesh agent start --name bob &

# Alice 修改了一个 API
agent-mesh send --from alice --to bob \
  --content "I'm changing user_service/api.py response format" \
  --intent notification

# 验证：Bob 的 agent 自动回复
sleep 5
agent-mesh inbox --agent bob
# 应该看到 Bob 的 agent 自动发来的确认消息
```

#### 3.2 自然语言查询
**为什么：** 让非技术人员也能用。
**做法：**
- 接入 LLM，把自然语言转成结构化查询
- 支持问："谁最了解认证模块？" → 自动调用 experts + search

**测试方法：**
```bash
agent-mesh ask "上次谁修了 Redis 连接超时的问题？"
# 验证：返回相关 commit 和人员信息

agent-mesh ask "如果我要改用户表结构，需要通知谁？"
# 验证：返回所有相关人和他们的关联度
```

#### 3.3 知识自动更新
**为什么：** 知识会过时，需要自动维护。
**做法：**
- 同一问题被多次修复 → 自动降低旧方案的置信度
- 代码被删除 → 对应知识标记为 deprecated
- 长期无人引用的知识 → 降低权重

---

### 阶段 4：开源运营（持续）

#### 4.1 项目包装
- [ ] 录制 Demo GIF（用 terminalizer 或 vhs）
- [ ] 写高质量 README（问题 → 方案 → 快速开始 → 架构图）
- [ ] 添加 Contributing Guide
- [ ] 添加 CI/CD（GitHub Actions）
- [ ] 发布到 PyPI（`pip install agent-mesh`）
- [ ] 写博客文章介绍（Medium/掘金/知乎）

#### 4.2 社区建设
- [ ] 提交到 awesome-python 列表
- [ ] 在 HN/Reddit/V2EX 发布
- [ ] 准备 Issue 模板
- [ ] 准备 PR 模板
- [ ] 设置 Discussions 板块

---

## 三、每个功能的测试方法速查表

| 功能 | 测试命令 | 预期结果 |
|------|----------|----------|
| 全量扫描 | `agent-mesh scan ./repo` | 显示 commits/people/knowledge 统计 |
| 增量扫描 | 连续两次 scan | 第二次只处理新 commit |
| 语义搜索 | `agent-mesh search "关键词"` | 返回按相关度排序的结果 |
| 专家查找 | `agent-mesh experts "主题"` | 返回人员列表和相关度 |
| 时间线 | `agent-mesh timeline email` | 显示该用户的活动列表 |
| 发消息 | `agent-mesh send --from A --to B --content "..."` | 显示 message ID |
| 收件箱 | `agent-mesh inbox --agent A` | 显示未读消息 |
| 广播 | 需要先创建多个 person | 消息发送给所有人 |
| 知识共享 | `agent-mesh send --intent knowledge_share` | 创建知识条目 + 消息 |
| 变更通知 | `agent-mesh notify --file path --from A --to B` | 通知相关人 |
| API 服务 | `agent-mesh serve` | 访问 /docs 看 Swagger |
| 统计 | `agent-mesh stats` | 显示图谱数据 |

### 运行全部单元测试
```bash
source .venv/bin/activate
pytest tests/ -v
```

### 测试 API 端点（服务启动后）
```bash
# 搜索
curl -X POST http://localhost:8100/search \
  -H "Content-Type: application/json" \
  -d '{"query": "test", "limit": 5}'

# 统计
curl http://localhost:8100/stats

# 发消息
curl -X POST "http://localhost:8100/messages/send?agent_name=alice" \
  -H "Content-Type: application/json" \
  -d '{"to_agent":"bob","intent":"notification","content":"hello"}'
```

---

## 四、优先级建议（如果你时间有限）

只做这 3 件事就能让项目质变：

1. **GitHub Webhook + PR 影响分析** — 这是杀手级功能，没人做过
2. **`pip install agent-mesh` 一键安装** — 降低使用门槛
3. **录一个 30 秒 Demo GIF** — GitHub 上的第一印象

这三件事做完，项目就具备了高星的潜力。
