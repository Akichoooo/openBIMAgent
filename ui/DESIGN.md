# openBIMAgent 界面设计规则（DESIGN.md）

> 借鉴 Google Stitch 的 **DESIGN.md**：一份 agent 友好、可导入导出的设计规则文件。
> 作用：改 UI 的 agent 和写代码的人守同一套口径，避免"重构把规范改坏"。
> 规则冲突时以本文件为准；改了规则就改这里，不要只改某个组件。

## 1. 画布为王
- 画布是主体，对话是辅助。默认不常驻会话列表；对话收成悬浮球或右侧可收起卡片。
- 3D 是 **OpenSCAD CLI 渲染出的白模 PNG**，不是 three.js 交互视口。前端只消费 `preview.images` / `preview.revision` / `render_duration_ms`。
- 所有"看图"操作（视角切换、前后对比、视角宫格、汇报页）都在画布上完成，不新开页面。

## 2. 每次生成都落在画布上，不覆盖
- 一次求解 / 纠偏 = 画布上一个版本卡（iter N），并排可比、可回滚。
- 一次纠偏给 2–3 个候选（variants），点「选用」才进入下一轮；候选必须基于同一版 IR。
- 前后对比 = 同一视角两版渲染图 + 分割线；**分割线默认对到纠偏点**，左边纠偏前、右边纠偏后。

## 3. token 三层（照 Figma variables）
`primitives（原始值） → semantic（语义，light / dark 两个 mode） → 组件只引用 semantic`
- 禁止在组件里写裸 hex、裸圆角、裸阴影。
- 暗色**只改 semantic 层**，组件一行不动。
  （现状：onyx 材质类全挂在 `:root:not(.dark)` 下，暗色下全部失效，必须按此重写。）
- 加一条 lint：出现裸色值 / 裸圆角即报错（对应 Figma 的 Check designs）。

## 4. 布局用容器约束，不用绝对宽度
- 顶栏 / 中列 / 浮层全部 hug / fill / wrap + 折叠优先级；1366 宽下不许横向溢出。
- 一屏最多一个主滚动区；中列不许再套三层嵌套滚动。
- 浮层统一一个 slot 容器（标题 + 内容 + 动作），内容可换、壳不变（对应 Figma slots）。

## 5. 动效
- 面板显隐、模式切换用属性过渡（opacity / transform），不用 `hidden` 硬切。
- 全局遵守 `prefers-reduced-motion`。
- 等待用骨架屏或进度条，`render_duration_ms` 可用；禁止把 `animate-pulse` 挂在「停止」按钮上。

## 6. 交付与口径锁（UI 不得简化）
- 导出三层状态必须齐全：宿主结果 / IFC 生成 / IFC 检查 + 重试 IFC。
- 审批门 `approval_requested` 未过不许导出。
- **DN ≠ 外径**；内外径一律取 IR；轴线高程 = 管底 + 内半径。
- 参数锁：已锁参数不参与纠偏。
- OpenSCAD 缺失 → 显示 `render_unavailable`，**不伪造图**。
- IR 1.0 → 1.1 升级路径不能被 UI 改坏。

## 7. 版本 checkpoint
- 每次收敛写一条：改了什么 / 依据哪条规范 / critic 分数变化。描述即 changelog。

## 8. 五态都要有设计
- 空态、加载、错误、无权限、破坏性操作，缺一不可；不能只画"理想态"。
