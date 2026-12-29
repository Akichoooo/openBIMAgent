import React, { useEffect, useMemo, useRef, useState } from "react"
import { Canvas, useFrame, useThree } from "@react-three/fiber"
import { OrbitControls, Grid, Html, Line } from "@react-three/drei"
import * as THREE from "three"
import { parseSceneGeometry, pipeLabel, type Point3, type SceneFrame, type ScenePipe } from "./sceneGeometry"

export interface Scene3DProps {
  irData?: any
  previewIrData?: any
  isDark?: boolean
  showGrid?: boolean
  verticalExag?: boolean
  autoRotate?: boolean
  cameraResetKey?: number
  selectedId?: string | null
  onSelectObject?: (id: string | null) => void
  focusTarget?: Point3 | null
  focusSeq?: number
  issueIds?: Set<string>
  warningIds?: Set<string>
  lockedIds?: Set<string>
  compactLabels?: boolean
  /** 共享取景：纠偏前后对比时两个 Canvas 必须用同一 origin/radius，否则分割线两侧不是同一相机 */
  frame?: SceneFrame | null
  /** 右侧被浮动对话卡遮挡的宽度（px）：把模型中心移到可见区中心 */
  rightInset?: number
  /** 对比模式下上层画布不接收指针事件，关闭标签交互与 OrbitControls */
  interactive?: boolean
  /** 相机同步桥：master 发布、follower 跟随（对比模式下上层 Canvas 不接收指针事件，无反馈环） */
  cameraBridge?: CameraBridge | null
  cameraRole?: "master" | "follower"
  /** 是否在 3D 视口渲染规范净距安全包络壳（Clearance Ghost） */
  showClearanceGhost?: boolean
  /** 3D 交互剖切面位置（0..1 沿主轴比例；null 表示关闭剖切） */
  sectionRatio?: number | null
  /** 当前 BCF 冲突视点（渲染 3D 红色冲突高亮球与标尺提示） */
  activeViewpoint?: { focus_center_m?: [number, number, number] | null; detail?: string; rule_id?: string; measured_value?: any; required_value?: any } | null
}

export interface CameraBridge {
  position: THREE.Vector3
  target: THREE.Vector3
  ready: boolean
}

export function createCameraBridge(): CameraBridge {
  return { position: new THREE.Vector3(), target: new THREE.Vector3(), ready: false }
}

function ViewOffset({ inset }: { inset: number }) {
  const invalidate = useThree((s) => s.invalidate)
  const camera = useThree((s) => s.camera)
  const size = useThree((s) => s.size)
  useEffect(() => {
    if (!(camera instanceof THREE.PerspectiveCamera)) return
    if (inset > 0) camera.setViewOffset(size.width, size.height, inset / 2, 0, size.width, size.height)
    else camera.clearViewOffset()
    camera.updateProjectionMatrix()
    invalidate()
  }, [camera, size.width, size.height, inset, invalidate])
  return null
}

function CameraSync({
  bridge,
  role,
  controlsRef,
}: {
  bridge: CameraBridge
  role: "master" | "follower"
  controlsRef: React.MutableRefObject<any>
}) {
  const camera = useThree((s) => s.camera)
  const invalidate = useThree((s) => s.invalidate)
  useFrame(() => {
    if (role !== "master") return
    const controls = controlsRef.current
    bridge.position.copy(camera.position)
    if (controls) bridge.target.copy(controls.target)
    bridge.ready = true
  })
  useEffect(() => {
    if (role !== "follower") return
    let raf = 0
    const tick = () => {
      if (bridge.ready) {
        const dPos = camera.position.distanceTo(bridge.position)
        const controls = controlsRef.current
        const curTarget = controls ? controls.target : bridge.target
        const dTarget = Math.abs(curTarget.x - bridge.target.x) + Math.abs(curTarget.y - bridge.target.y) + Math.abs(curTarget.z - bridge.target.z)
        if (dPos > 1e-4 || dTarget > 1e-4) {
          camera.position.copy(bridge.position)
          if (controls) {
            controls.target.copy(bridge.target)
            controls.update()
          } else {
            camera.lookAt(bridge.target)
          }
          invalidate()
        }
      }
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [role, bridge, camera, controlsRef, invalidate])
  return null
}

/** Three uses Y up; only the display origin changes, never the source elevations. */
const toThree = (p: Point3, origin: Point3): Point3 => [p[0] - origin[0], p[2] - origin[2], p[1] - origin[1]]

function CameraRig({
  radius,
  resetKey,
  origin,
  vscale,
  focusTarget,
  focusSeq,
  controlsRef,
}: {
  radius: number
  resetKey: string
  origin: Point3
  vscale: number
  focusTarget?: Point3 | null
  focusSeq?: number
  controlsRef: React.MutableRefObject<any>
}) {
  const { get, invalidate } = useThree()
  const lastFocusSeqRef = useRef(0)

  useEffect(() => {
    const camera = get().camera
    const { size } = get()
    if (!(camera instanceof THREE.PerspectiveCamera)) return
    const vertical = THREE.MathUtils.degToRad(camera.fov / 2)
    const horizontal = Math.atan(Math.tan(vertical) * size.width / Math.max(1, size.height))
    const distance = radius / Math.sin(Math.min(vertical, horizontal)) * 1.2
    camera.position.copy(new THREE.Vector3(0.65, 0.55, 0.75).normalize().multiplyScalar(distance))
    camera.near = Math.max(0.001, distance / 10000)
    camera.far = Math.max(1000, distance * 30)
    camera.lookAt(0, 0, 0)
    camera.updateProjectionMatrix()
    if (controlsRef.current) {
      controlsRef.current.target.set(0, 0, 0)
      controlsRef.current.update()
    }
    invalidate()
  }, [get, invalidate, radius, resetKey, controlsRef])

  useEffect(() => {
    if (!focusTarget || !focusSeq || focusSeq === lastFocusSeqRef.current) return
    lastFocusSeqRef.current = focusSeq
    const camera = get().camera
    if (!(camera instanceof THREE.PerspectiveCamera)) return
    const t = toThree(focusTarget, origin)
    const scaledTarget = new THREE.Vector3(t[0], t[1] * vscale, t[2])
    const offset = new THREE.Vector3(0.65, 0.55, 0.75).normalize().multiplyScalar(Math.max(8, Math.min(24, radius * 0.45)))
    camera.position.copy(scaledTarget).add(offset)
    camera.lookAt(scaledTarget)
    camera.updateProjectionMatrix()
    invalidate()
    if (controlsRef.current) {
      controlsRef.current.target.copy(scaledTarget)
      controlsRef.current.update()
    }
  }, [focusSeq, focusTarget, origin, vscale, radius, get, controlsRef, invalidate])

  return null
}

/** Preserve every straight edge of the compiled path; smoothing would change geometry. */
function CylinderEdge({
  a,
  b,
  radius,
  color,
  capsule = false,
  opacity = 1,
  onClick,
  onPointerOver,
  onPointerOut,
}: {
  a: Point3
  b: Point3
  radius: number
  color: string
  capsule?: boolean
  opacity?: number
  onClick?: (e: any) => void
  onPointerOver?: (e: any) => void
  onPointerOut?: (e: any) => void
}) {
  const { length, midpoint, quaternion } = useMemo(() => {
    const start = new THREE.Vector3(...a), end = new THREE.Vector3(...b)
    const direction = end.clone().sub(start)
    const len = direction.length()
    return {
      length: len,
      midpoint: start.clone().add(end).multiplyScalar(0.5),
      quaternion: len > 1e-9
        ? new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), direction.normalize())
        : new THREE.Quaternion(),
    }
  }, [a, b])
  if (length < 1e-9) return null
  const transparent = opacity < 1
  return (
    <group onClick={onClick} onPointerOver={onPointerOver} onPointerOut={onPointerOut}>
      <mesh position={midpoint} quaternion={quaternion}>
        <cylinderGeometry args={[radius, radius, length, 24]} />
        <meshStandardMaterial color={color} roughness={0.65} transparent={transparent} opacity={opacity} depthWrite={!transparent} />
      </mesh>
      {capsule && [a, b].map((p, i) => (
        <mesh key={i} position={p}>
          <sphereGeometry args={[radius, 24, 16]} />
          <meshStandardMaterial color={color} roughness={0.65} transparent={transparent} opacity={opacity} depthWrite={!transparent} />
        </mesh>
      ))}
    </group>
  )
}

function Pipe({
  pipe,
  origin,
  selected,
  hovered,
  hasError,
  hasWarning,
  isLocked,
  compactLabels,
  labelTier = 0,
  interactive = true,
  onSelect,
  onHover,
}: {
  pipe: ScenePipe
  origin: Point3
  selected: boolean
  hovered: boolean
  hasError: boolean
  hasWarning: boolean
  isLocked: boolean
  compactLabels: boolean
  labelTier?: number
  interactive?: boolean
  onSelect?: (id: string) => void
  onHover?: (id: string | null) => void
}) {
  const path = (pipe.axis ?? pipe.points).map(p => toThree(p, origin))
  const mid = path[Math.floor(path.length / 2)]
  const color = selected ? "#6366f1" : hasError ? "#ef4444" : hasWarning ? "#f59e0b" : "#3b82f6"
  const showFull = !compactLabels || selected || hovered || hasError || hasWarning || isLocked

  return (
    <group>
      {pipe.solid ? path.slice(1).map((p, i) => (
        <CylinderEdge
          key={i}
          a={path[i]}
          b={p}
          radius={(pipe.outer! / 2000) * (selected ? 1.25 : 1)}
          color={color}
          onClick={interactive ? (e) => { e.stopPropagation(); onSelect?.(pipe.id) } : undefined}
          onPointerOver={interactive ? (e) => { e.stopPropagation(); onHover?.(pipe.id); document.body.style.cursor = "pointer" } : undefined}
          onPointerOut={interactive ? () => { onHover?.(null); document.body.style.cursor = "auto" } : undefined}
        />
      )) : (
        <Line
          points={path}
          color={selected ? "#6366f1" : hasError ? "#ef4444" : hasWarning ? "#f59e0b" : "#60a5fa"}
          lineWidth={selected ? 2.8 : 1.7}
          dashed
          dashSize={0.6}
          gapSize={0.35}
          onClick={interactive ? (e) => { e.stopPropagation(); onSelect?.(pipe.id) } : undefined}
          onPointerOver={interactive ? (e) => { e.stopPropagation(); onHover?.(pipe.id); document.body.style.cursor = "pointer" } : undefined}
          onPointerOut={interactive ? () => { onHover?.(null); document.body.style.cursor = "auto" } : undefined}
        />
      )}
      {showFull && (
        <Html position={mid} center zIndexRange={[5, 0]} style={{ pointerEvents: interactive ? "auto" : "none" }}>
          <button
            type="button"
            disabled={!interactive}
            onClick={interactive ? (e) => { e.stopPropagation(); onSelect?.(pipe.id) } : undefined}
            style={{ marginTop: `${8 + labelTier * 16}px` }}
            className={`w-max max-w-56 sm:max-w-72 rounded border px-2 py-0.5 text-[11px] font-medium shadow-sm transition-colors ${
              selected
                ? "border-indigo-500 bg-indigo-600 text-white"
                : hasError
                ? "border-rose-500/80 bg-background/95 text-rose-600 dark:text-rose-400"
                : hasWarning
                ? "border-amber-500/80 bg-background/95 text-amber-700 dark:text-amber-300"
                : "border-border bg-background/95 text-foreground"
            }`}
          >
            {compactLabels && !selected && !hovered ? `${pipe.id}${hasError ? " · 碰撞" : hasWarning ? " · 待补" : ""}` : pipeLabel(pipe)}
            {isLocked ? " [锁定]" : ""}
          </button>
        </Html>
      )}
    </group>
  )
}

export const Scene3D: React.FC<Scene3DProps> = ({
  irData,
  previewIrData,
  isDark = true,
  showGrid = true,
  verticalExag = false,
  autoRotate = false,
  cameraResetKey = 0,
  selectedId = null,
  onSelectObject,
  focusTarget = null,
  focusSeq = 0,
  issueIds,
  warningIds,
  lockedIds,
  compactLabels = true,
  frame = null,
  rightInset = 0,
  interactive = true,
  cameraBridge = null,
  cameraRole = "master",
  showClearanceGhost = false,
  sectionRatio = null,
  activeViewpoint = null,
}) => {
  const scene = useMemo(() => parseSceneGeometry(irData), [irData])
  const previewScene = useMemo(() => (previewIrData ? parseSceneGeometry(previewIrData) : null), [previewIrData])
  const [hoveredId, setHoveredId] = useState<string | null>(null)
  const controlsRef = useRef<any>(null)

  useEffect(() => {
    return () => {
      document.body.style.cursor = "auto"
    }
  }, [])

  const vscale = verticalExag ? 3 : 1
  const bounds = frame?.bounds ?? scene.bounds
  const origin = frame?.origin ?? scene.bounds.center
  const radius = frame ? frame.radius : Math.max(0.75, Math.hypot(...scene.bounds.max.map((v, i) => (v - scene.bounds.min[i]) * (i === 2 ? vscale : 1))) / 2)
  const resetKey = `${JSON.stringify(bounds)}:${vscale}:${cameraResetKey}`
  const gridSize = Math.max(10, bounds.span * 2)
  const gridElevation = (bounds.min[2] - origin[2]) * vscale
  const gridSpan = bounds.span

  return (
    <Canvas
      className="w-full h-full block"
      frameloop={autoRotate ? "always" : "demand"}
      dpr={[1, 1.5]}
      camera={{ fov: 46 }}
    >
      <color attach="background" args={[isDark ? "#0b1220" : "#f8fafc"]} />
      <ambientLight intensity={0.9} />
      <directionalLight position={[radius, radius * 2, radius]} intensity={1.5} />
      <ViewOffset inset={rightInset} />
      {cameraBridge && <CameraSync bridge={cameraBridge} role={cameraRole} controlsRef={controlsRef} />}
      <CameraRig
        radius={radius}
        resetKey={resetKey}
        origin={origin}
        vscale={vscale}
        focusTarget={focusTarget}
        focusSeq={focusSeq}
        controlsRef={controlsRef}
      />
      {showGrid && (
        <Grid
          position={[0, gridElevation, 0]}
          args={[gridSize, gridSize]}
          cellSize={Math.max(1, 10 ** Math.floor(Math.log10(gridSpan / 10)))}
          sectionSize={Math.max(5, 10 ** Math.floor(Math.log10(gridSpan / 2)))}
          cellColor={isDark ? "#1e293b" : "#cbd5e1"}
          sectionColor={isDark ? "#334155" : "#94a3b8"}
          fadeDistance={gridSize * 2}
        />
      )}
      <group scale={[1, vscale, 1]}>
        {scene.nodes.map((n, i) => {
          const point = toThree(n.point, origin)
          const top = toThree([n.point[0], n.point[1], n.ground ?? n.point[2]], origin)
          const bottom = toThree([n.point[0], n.point[1], n.invert ?? n.point[2]], origin)
          const selected = selectedId === n.id
          const hovered = hoveredId === n.id
          const isLocked = lockedIds?.has(n.id) ?? false
          const hasError = issueIds?.has(n.id) ?? false
          const showDetail = !compactLabels || selected || hovered || isLocked || hasError
          return (
            <group key={`${n.id}-${i}`}>
              {n.ground !== null && n.invert !== null && (
                <Line points={[bottom, top]} color={selected ? "#6366f1" : isDark ? "#cbd5e1" : "#475569"} lineWidth={selected ? 2 : 1} dashed dashSize={0.2} gapSize={0.2} />
              )}
              <mesh
                position={point}
                onClick={interactive ? (e) => { e.stopPropagation(); onSelectObject?.(n.id) } : undefined}
                onPointerOver={interactive ? (e) => { e.stopPropagation(); setHoveredId(n.id); document.body.style.cursor = "pointer" } : undefined}
                onPointerOut={interactive ? () => { setHoveredId(null); document.body.style.cursor = "auto" } : undefined}
              >
                <sphereGeometry args={[Math.max(0.28, radius * 0.012), 16, 12]} />
                <meshStandardMaterial color={selected ? "#6366f1" : isLocked ? "#0284c7" : "#38bdf8"} />
              </mesh>
              <Html position={top} center zIndexRange={[5, 0]} style={{ pointerEvents: interactive ? "auto" : "none" }}>
                <button
                  type="button"
                  disabled={!interactive}
                  onClick={interactive ? (e) => { e.stopPropagation(); onSelectObject?.(n.id) } : undefined}
                  className={`w-max max-w-56 sm:max-w-72 rounded border px-2 py-0.5 text-left text-[11px] shadow-sm transition-colors ${
                    selected
                      ? "border-indigo-500 bg-indigo-600 text-white"
                      : isLocked
                      ? "border-sky-500/80 bg-background/95 text-sky-700 dark:text-sky-300"
                      : "border-border bg-background/95 text-foreground"
                  }`}
                  style={{ marginBottom: `${24 + (i % 4) * 18}px` }}
                >
                  <div className="font-medium flex items-center gap-1">
                    <span>{n.id}</span>
                    {isLocked && <span className="text-[10px] font-mono">[已锁]</span>}
                    {showDetail && <span className="font-normal opacity-80">· 井位示意</span>}
                  </div>
                  {showDetail && (
                    <div className={`font-mono text-[10px] ${selected ? "text-indigo-100" : "text-muted-foreground"}`}>
                      {n.ground !== null ? `地面 ${n.ground.toFixed(2)}m` : "地面未知"}{n.invert !== null ? ` · 内底 ${n.invert.toFixed(2)}m` : ""}
                    </div>
                  )}
                </button>
              </Html>
            </group>
          )
        })}

        {scene.pipes.map((pipe, i) => (
          <Pipe
            key={`${pipe.id}-${i}`}
            pipe={pipe}
            origin={origin}
            selected={selectedId === pipe.id}
            hovered={hoveredId === pipe.id}
            hasError={issueIds?.has(pipe.id) ?? false}
            hasWarning={warningIds?.has(pipe.id) ?? false}
            isLocked={lockedIds?.has(pipe.id) ?? false}
            compactLabels={compactLabels}
            labelTier={i % 3}
            interactive={interactive}
            onSelect={(id) => onSelectObject?.(id)}
            onHover={setHoveredId}
          />
        ))}

        {/* Ghost Diff Overlay: proposed CEGIS / repair path before applying */}
        {previewScene && (
          <group>
            {previewScene.pipes.map((pipe, i) => {
              const path = (pipe.axis ?? pipe.points).map(p => toThree(p, origin))
              return (
                <group key={`ghost-p-${pipe.id}-${i}`}>
                  <Line points={path} color="#10b981" lineWidth={3} dashed dashSize={0.8} gapSize={0.4} />
                  {pipe.solid && path.slice(1).map((p, k) => (
                    <CylinderEdge key={k} a={path[k]} b={p} radius={pipe.outer! / 2000} color="#10b981" opacity={0.35} />
                  ))}
                </group>
              )
            })}
            {previewScene.nodes.filter(n => !scene.nodes.some(sn => sn.id === n.id)).map((n, i) => (
              <Html key={`ghost-n-${n.id}-${i}`} position={toThree(n.point, origin)} center zIndexRange={[5, 0]} style={{ pointerEvents: "none" }}>
                <div className="rounded border border-emerald-500 bg-emerald-500/90 px-1.5 py-0.5 text-[10px] font-mono text-white shadow">
                  +{n.id} (建议新增)
                </div>
              </Html>
            ))}
          </group>
        )}

        {scene.obstacles.map((o, i) => {
          const position: Point3 = o.kind === "aabb" ? o.min.map((v, j) => (v + o.max[j]) / 2) as Point3 : o.start.map((v, j) => (v + o.end[j]) / 2) as Point3
          const selected = selectedId === o.id
          const hasError = issueIds?.has(o.id) ?? false
          const color = selected ? "#e11d48" : hasError ? "#ef4444" : "#d97706"
          return (
            <group key={`${o.id}-${i}`}>
              {o.kind === "aabb" ? (
                <mesh
                  position={toThree(position, origin)}
                  onClick={interactive ? (e) => { e.stopPropagation(); onSelectObject?.(o.id) } : undefined}
                >
                  <boxGeometry args={[o.max[0] - o.min[0], o.max[2] - o.min[2], o.max[1] - o.min[1]]} />
                  <meshStandardMaterial color={color} transparent opacity={selected ? 0.65 : 0.45} depthWrite={false} />
                </mesh>
              ) : (
                <CylinderEdge
                  a={toThree(o.start, origin)}
                  b={toThree(o.end, origin)}
                  radius={o.outer / 2000}
                  color={color}
                  capsule
                  onClick={interactive ? (e) => { e.stopPropagation(); onSelectObject?.(o.id) } : undefined}
                />
              )}
              <Html position={toThree(position, origin)} center zIndexRange={[5, 0]} style={{ pointerEvents: interactive ? "auto" : "none" }}>
                <button
                  type="button"
                  disabled={!interactive}
                  onClick={interactive ? (e) => { e.stopPropagation(); onSelectObject?.(o.id) } : undefined}
                  className={`mb-10 w-max max-w-56 sm:max-w-72 rounded border px-2 py-0.5 text-[11px] font-medium shadow-sm ${
                    selected
                      ? "border-rose-600 bg-rose-600 text-white"
                      : "border-amber-600/60 bg-background/95 text-amber-700 dark:text-amber-300"
                  }`}
                >
                  {o.id} · {o.kind === "aabb" ? "障碍物包围盒" : `既有管 OD ${o.outer}mm`}
                </button>
              </Html>
              {/* 规范最小净距安全包络壳（Clearance Ghost，GB 50289 竖向 0.15m / 水平 0.5m 参考包络） */}
              {showClearanceGhost && o.kind === "aabb" && (
                <mesh position={toThree(position, origin)}>
                  <boxGeometry args={[(o.max[0] - o.min[0]) + 1.0, (o.max[2] - o.min[2]) + 0.3, (o.max[1] - o.min[1]) + 1.0]} />
                  <meshStandardMaterial color="#ef4444" wireframe transparent opacity={0.45} depthWrite={false} />
                </mesh>
              )}
              {showClearanceGhost && o.kind === "existing_pipe" && (
                <CylinderEdge
                  a={toThree(o.start, origin)}
                  b={toThree(o.end, origin)}
                  radius={(o.outer / 2000) + 0.15}
                  color="#ef4444"
                  opacity={0.18}
                  capsule
                />
              )}
            </group>
          )
        })}

        {/* 交互式 3D 桩号剖切面指示板（钉住于选定桩号，不随旋转误生成） */}
        {sectionRatio != null && (
          <mesh
            position={[
              (scene.bounds.min[0] - origin[0]) + (scene.bounds.max[0] - scene.bounds.min[0]) * sectionRatio,
              0,
              0,
            ]}
            rotation={[0, Math.PI / 2, 0]}
          >
            <planeGeometry args={[Math.max(8, scene.bounds.span * 0.7), Math.max(6, scene.bounds.span * 0.45)]} />
            <meshStandardMaterial color="#0ea5e9" transparent opacity={0.14} side={THREE.DoubleSide} depthWrite={false} />
          </mesh>
        )}

        {/* BCF 冲突视点 3D 标尺标注 */}
        {activeViewpoint?.focus_center_m && (
          <group position={toThree(activeViewpoint.focus_center_m, origin)}>
            <mesh>
              <sphereGeometry args={[0.22, 16, 16]} />
              <meshStandardMaterial color="#ef4444" emissive="#ef4444" emissiveIntensity={0.6} />
            </mesh>
            <Html center zIndexRange={[10, 0]} style={{ pointerEvents: "none" }}>
              <div className="mb-8 rounded-lg border border-rose-500/70 bg-rose-950/90 px-2 py-1 text-[10px] font-mono text-rose-100 shadow-lg whitespace-nowrap">
                {activeViewpoint.rule_id || "BCF 冲突视点"}
                {activeViewpoint.measured_value != null && activeViewpoint.required_value != null
                  ? ` · 实测 ${activeViewpoint.measured_value} / 要求 ${activeViewpoint.required_value}`
                  : ""}
              </div>
            </Html>
          </group>
        )}
      </group>
      {interactive && (
        <OrbitControls
          ref={controlsRef}
          key={resetKey}
          enableDamping
          dampingFactor={0.08}
          autoRotate={autoRotate}
          autoRotateSpeed={0.8}
          minDistance={radius * 0.1}
          maxDistance={radius * 30}
        />
      )}
    </Canvas>
  )
}
