/**
 * 文件管理。
 *
 * **按云盘的样式做**：大图标 + 文件名 + 勾选框 + 可排序的表头。
 * 文件管理器的心智模型是"一格一格看"，不是"表格里查字段"——
 * 用户想的是"我的文件长什么样"，不是"每列是什么意思"。
 *
 * **单击选中、双击打开**——跟云盘一致。下载是有副作用的动作，
 * 单击就下载容易误伤（想选中结果下错了）。
 *
 * **目录逐层懒加载**：一次把整棵树端上来，节点一多就渲染不动；
 * 展开哪个节点才去拉哪一层的子项。
 */

import {
  AppstoreOutlined,
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  FolderOpenOutlined,
  FolderOutlined,
  MoreOutlined,
  PlusOutlined,
  ReloadOutlined,
  UnorderedListOutlined,
  UploadOutlined,
} from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import {
  App,
  Breadcrumb,
  Button,
  Checkbox,
  Dropdown,
  Empty,
  Input,
  Modal,
  Popconfirm,
  Segmented,
  Select,
  Space,
  Tree,
  Typography,
  Upload,
} from 'antd'
import type { MenuProps, TreeDataNode } from 'antd'
import { useCallback, useEffect, useMemo, useState } from 'react'

import {
  type ProjectFileNode,
  fetchDownloadUrl,
  fetchProjectFiles,
  useCreateFolder,
  useDeleteFile,
  useProjectFiles,
  useRenameFile,
  useUploadFile,
} from '@/api/fileManager'
import { useProjects } from '@/api/projects'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'

/** 目录树的根节点键。与后端的"根目录"（parent_id 为空）对应。 */
const ROOT_KEY = 'root'

/** 计数那一列的宽度。行尾留同样宽的白，表头与行才对得齐。 */
const COUNT_WIDTH = 130

/** 视图：列表像云盘的列表视图，网格像云盘的网格视图。 */
type ViewMode = 'list' | 'grid'
/** 可排序的列。 */
type SortKey = 'name' | 'size' | 'updated_at'
type SortOrder = 'asc' | 'desc'

/** 字节数转人类可读。 */
function formatSize(bytes: number): string {
  if (!bytes) {
    return '—'
  }
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let value = bytes
  let index = 0
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024
    index += 1
  }
  return `${value.toFixed(index === 0 ? 0 : 1)} ${units[index]}`
}

/** 时间戳转本地时间。 */
function formatTime(value: string | null): string {
  if (!value) {
    return '—'
  }
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString()
}

/** 往树里塞子节点。 */
function patchTree(
  nodes: TreeDataNode[],
  key: string,
  children: TreeDataNode[],
): TreeDataNode[] {
  return nodes.map((node) => {
    if (node.key === key) {
      return { ...node, children, isLeaf: children.length === 0 }
    }
    if (node.children) {
      return { ...node, children: patchTree(node.children, key, children) }
    }
    return node
  })
}

/** 文件夹与文件的图标。**用 CSS 画**——云盘里那个蓝色文件夹是辨识度最高的东西。 */
function FileIcon({ kind }: { kind: 'FOLDER' | 'FILE' }) {
  return <span className={`file-icon file-icon--${kind === 'FOLDER' ? 'folder' : 'file'}`} />
}

export function FileManagerPage() {
  const { message } = App.useApp()
  const client = useQueryClient()
  const projects = useProjects()

  const [projectId, setProjectId] = useState<string | undefined>()
  const [currentId, setCurrentId] = useState<string | null>(null)
  const [keyword, setKeyword] = useState('')
  const [treeData, setTreeData] = useState<TreeDataNode[]>([])
  const [expandedKeys, setExpandedKeys] = useState<string[]>([])
  // 节点 id → {名字, 父目录 id}。面包屑靠它往上回溯。
  const [pathIndex, setPathIndex] = useState<Record<string, { name: string; parent: string }>>({})

  const [view, setView] = useState<ViewMode>('list')
  const [sortKey, setSortKey] = useState<SortKey>('name')
  const [sortOrder, setSortOrder] = useState<SortOrder>('asc')
  const [selected, setSelected] = useState<string[]>([])

  const [folderOpen, setFolderOpen] = useState(false)
  const [folderName, setFolderName] = useState('')
  const [renameTarget, setRenameTarget] = useState<ProjectFileNode | null>(null)
  const [renameValue, setRenameValue] = useState('')

  const projectItems = useMemo(() => projects.data?.items ?? [], [projects.data])
  const current = useProjectFiles(projectId, currentId, keyword)
  const createFolder = useCreateFolder(projectId ?? '')
  const uploadFile = useUploadFile(projectId ?? '')
  const renameFile = useRenameFile(projectId ?? '')
  const deleteFile = useDeleteFile(projectId ?? '')

  // **默认选第一个项目**——文件属于项目，没有项目就什么都干不了，
  // 让用户先想一遍"我该看哪个项目"是白费一步
  useEffect(() => {
    if (!projectId && projectItems.length > 0) {
      setProjectId(projectItems[0].id)
    }
  }, [projectId, projectItems])

  // 换项目就回到根目录——上一个项目的路径在新项目里没有意义
  useEffect(() => {
    setCurrentId(null)
    setKeyword('')
    setTreeData([])
    setExpandedKeys([])
    setPathIndex({})
    setSelected([])
  }, [projectId])

  // 换目录时清掉勾选——上一层的勾选不该带到下一层
  useEffect(() => {
    setSelected([])
  }, [currentId, keyword])

  const loadChildren = useCallback(
    async (key: string) => {
      if (!projectId) {
        return
      }
      const parentId = key === ROOT_KEY ? undefined : key
      const children = await fetchProjectFiles(projectId, { parent_id: parentId })
      // **目录树里只放目录**——文件不是目录，
      // 混在树里点进去是空的
      const nodes: TreeDataNode[] = children
        .filter((item) => item.kind === 'FOLDER')
        .map((item) => ({
          key: item.id,
          title: item.name,
          isLeaf: false,
          icon: <FolderOutlined />,
        }))
      setPathIndex((previous) => {
        const next = { ...previous }
        for (const item of children) {
          next[item.id] = {
            name: item.name,
            parent: item.kind === 'FOLDER' ? (parentId ?? ROOT_KEY) : (item.parent_id ?? ''),
          }
        }
        return next
      })
      setTreeData((previous) => patchTree(previous, key, nodes))
    },
    [projectId],
  )

  // 首次选定项目就把根目录拉出来并展开
  useEffect(() => {
    if (!projectId) {
      return
    }
    setTreeData([
      {
        key: ROOT_KEY,
        title: '根目录',
        isLeaf: false,
        children: [],
        icon: <FolderOpenOutlined />,
      },
    ])
    setExpandedKeys([ROOT_KEY])
    void loadChildren(ROOT_KEY)
  }, [projectId, loadChildren])

  /** 当前目录的路径。 */
  const trail = useMemo(() => {
    const chain: ProjectFileNode[] = []
    let cursor: string | null = currentId
    while (cursor && cursor !== ROOT_KEY) {
      const entry = pathIndex[cursor]
      chain.unshift({
        id: cursor,
        name: entry?.name ?? '目录',
        kind: 'FOLDER',
        parent_id: null,
        size_bytes: 0,
        content_type: null,
        checksum_sha256: null,
        created_at: null,
        updated_at: null,
      })
      cursor = entry?.parent ? entry.parent : null
    }
    return chain
  }, [currentId, pathIndex])

  // 表格里看到的节点也要记住名字与父节点——
  // 用户可能从列表点进子目录，那条路径没在目录树里展开过
  useEffect(() => {
    const items = current.data ?? []
    if (items.length === 0) {
      return
    }
    setPathIndex((previous) => {
      const next = { ...previous }
      for (const item of items) {
        next[item.id] = {
          name: item.name,
          parent: item.kind === 'FOLDER' ? (item.parent_id ?? ROOT_KEY) : '',
        }
      }
      return next
    })
  }, [current.data])

  /** 排序后的列表。**目录永远排前面**——文件管理器的老规矩。 */
  const sorted = useMemo(() => {
    const list = [...(current.data ?? [])]
    const direction = sortOrder === 'asc' ? 1 : -1
    list.sort((a, b) => {
      if (a.kind !== b.kind) {
        return a.kind === 'FOLDER' ? -1 : 1
      }
      if (sortKey === 'name') {
        return a.name.localeCompare(b.name, 'zh-Hans-CN') * direction
      }
      if (sortKey === 'size') {
        return (a.size_bytes - b.size_bytes) * direction
      }
      const left = a.updated_at ? new Date(a.updated_at).getTime() : 0
      const right = b.updated_at ? new Date(b.updated_at).getTime() : 0
      return (left - right) * direction
    })
    return list
  }, [current.data, sortKey, sortOrder])

  const selectedNodes = useMemo(
    () => sorted.filter((item) => selected.includes(item.id)),
    [sorted, selected],
  )

  const allSelected = sorted.length > 0 && selected.length === sorted.length

  function toggleSort(key: SortKey): void {
    if (sortKey === key) {
      setSortOrder((previous) => (previous === 'asc' ? 'desc' : 'asc'))
      return
    }
    setSortKey(key)
    setSortOrder('asc')
  }

  function toggleSelect(id: string): void {
    setSelected((previous) =>
      previous.includes(id) ? previous.filter((item) => item !== id) : [...previous, id],
    )
  }

  function refreshTree(): void {
    if (!projectId) {
      return
    }
    void client.invalidateQueries({ queryKey: ['project-files', projectId] })
    void loadChildren(ROOT_KEY)
  }

  function openNode(node: ProjectFileNode): void {
    if (node.kind === 'FOLDER') {
      setCurrentId(node.id)
      return
    }
    void handleDownload(node)
  }

  async function handleUpload(file: File): Promise<void> {
    if (!projectId) {
      return
    }
    try {
      await uploadFile.mutateAsync({ file, parentId: currentId })
      message.success(`已上传 ${file.name}`)
      refreshTree()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '上传失败')
    }
  }

  async function handleCreateFolder(): Promise<void> {
    const name = folderName.trim()
    if (!name || !projectId) {
      return
    }
    try {
      await createFolder.mutateAsync({ name, parent_id: currentId })
      setFolderOpen(false)
      setFolderName('')
      message.success('目录已创建')
      refreshTree()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '创建目录失败')
    }
  }

  async function handleRename(): Promise<void> {
    if (!renameTarget || !projectId) {
      return
    }
    const name = renameValue.trim()
    if (!name) {
      return
    }
    try {
      await renameFile.mutateAsync({ fileId: renameTarget.id, name })
      setRenameTarget(null)
      message.success('已重命名')
      refreshTree()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '重命名失败')
    }
  }

  async function handleDelete(node: ProjectFileNode): Promise<void> {
    if (!projectId) {
      return
    }
    try {
      await deleteFile.mutateAsync(node.id)
      message.success(node.kind === 'FOLDER' ? '目录已删除' : '文件已删除')
      setSelected((previous) => previous.filter((id) => id !== node.id))
      // 删掉的正好是当前目录的话，退回上一级
      if (currentId === node.id) {
        setCurrentId(node.parent_id)
      }
      refreshTree()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '删除失败')
    }
  }

  async function handleDownload(node: ProjectFileNode): Promise<void> {
    if (!projectId) {
      return
    }
    try {
      const { url } = await fetchDownloadUrl(projectId, node.id)
      // **用锚点触发，不用 window.open**——新标签页会被弹窗拦截器挡掉，
      // 挡掉就变成"点了没反应"。后端也会带上 Content-Disposition，
      // 这里是同源下载的兜底文件名。
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = node.name
      document.body.appendChild(anchor)
      anchor.click()
      anchor.remove()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '取下载地址失败')
    }
  }

  /** 批量下载——逐个取限时地址再触发浏览器下载。 */
  async function handleBulkDownload(nodes: ProjectFileNode[]): Promise<void> {
    const files = nodes.filter((item) => item.kind === 'FILE')
    if (files.length === 0) {
      message.warning('选中的项里没有文件')
      return
    }
    const urls: string[] = []
    for (const file of files) {
      try {
        const { url } = await fetchDownloadUrl(projectId as string, file.id)
        urls.push(url)
      } catch {
        // **单个失败不中断整批**——有的文件可能已经没了
      }
    }
    if (urls.length === 0) {
      message.error('取下载地址失败')
      return
    }
    // **错开一点触发**——浏览器会把同一时间的一串下载当成弹窗拦掉
    urls.forEach((url, index) => {
      window.setTimeout(() => {
        const anchor = document.createElement('a')
        anchor.href = url
        anchor.download = ''
        document.body.appendChild(anchor)
        anchor.click()
        anchor.remove()
      }, index * 400)
    })
    message.success(`开始下载 ${urls.length} 个文件`)
  }

  async function handleBulkDelete(nodes: ProjectFileNode[]): Promise<void> {
    if (!projectId || nodes.length === 0) {
      return
    }
    let deleted = 0
    for (const node of nodes) {
      try {
        await deleteFile.mutateAsync(node.id)
        deleted += 1
      } catch {
        // 逐个删——有的可能已经被别人删了
      }
    }
    setSelected([])
    message.success(`已删除 ${deleted} 项`)
    refreshTree()
  }

  /** 单项操作菜单。 */
  function menuOf(node: ProjectFileNode): MenuProps['items'] {
    return [
      ...(node.kind === 'FILE'
        ? [
            {
              key: 'download',
              icon: <DownloadOutlined />,
              label: '下载',
              onClick: () => void handleDownload(node),
            },
          ]
        : []),
      {
        key: 'rename',
        icon: <EditOutlined />,
        label: '重命名',
        onClick: () => {
          setRenameTarget(node)
          setRenameValue(node.name)
        },
      },
      { type: 'divider' },
      {
        key: 'delete',
        icon: <DeleteOutlined />,
        danger: true,
        label: '删除',
        onClick: () => void handleDelete(node),
      },
    ]
  }

  const projectOptions = projectItems.map((item) => ({
    value: item.id,
    label: item.name,
  }))

  const items = sorted

  return (
    <Page
      title="文件管理"
      description="按项目组织的文件目录：建目录、传文件、下载与重命名"
      actions={
        <Space wrap size={8}>
          <Button icon={<ReloadOutlined />} onClick={refreshTree}>
            刷新
          </Button>
          <Button
            type="primary"
            icon={<PlusOutlined />}
            disabled={!projectId}
            onClick={() => setFolderOpen(true)}
          >
            新建目录
          </Button>
          <Upload
            showUploadList={false}
            beforeUpload={(file) => {
              void handleUpload(file)
              return false
            }}
            disabled={!projectId || uploadFile.isPending}
          >
            <Button icon={<UploadOutlined />} disabled={!projectId || uploadFile.isPending}>
              上传文件
            </Button>
          </Upload>
        </Space>
      }
      filters={
        <>
          <Select
            style={{ width: 220 }}
            placeholder="选择项目"
            value={projectId}
            options={projectOptions}
            onChange={(value) => setProjectId(value)}
            showSearch
            optionFilterProp="label"
          />
          <Input.Search
            allowClear
            style={{ width: 220 }}
            placeholder="按名字搜索"
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
          <Segmented
            value={view}
            onChange={(value) => setView(value as ViewMode)}
            options={[
              { value: 'list', icon: <UnorderedListOutlined />, title: '列表视图' },
              { value: 'grid', icon: <AppstoreOutlined />, title: '网格视图' },
            ]}
          />
        </>
      }
      bare
    >
      {!projectId ? (
        <div className="app-card" style={{ padding: 24 }}>
          <EmptyState description="先选一个项目，再管理它的文件" />
        </div>
      ) : (
        <div className="file-layout">
          <div className="app-card file-layout__tree" style={{ padding: 12 }}>
            <div className="section-label" style={{ marginBottom: 8 }}>
              目录
            </div>
            <Tree
              treeData={treeData}
              expandedKeys={expandedKeys}
              onExpand={(keys) => setExpandedKeys(keys as string[])}
              loadData={(node) => loadChildren(String(node.key))}
              onSelect={(keys) => {
                if (keys.length > 0) {
                  setCurrentId(keys[0] === ROOT_KEY ? null : String(keys[0]))
                }
              }}
              blockNode
            />
          </div>

          <div className="app-card file-layout__main">
            <Breadcrumb
              style={{ marginBottom: 12 }}
              items={[
                { title: <a onClick={() => setCurrentId(null)}>根目录</a> },
                ...trail.map((item) => ({
                  title: <a onClick={() => setCurrentId(item.id)}>{item.name}</a>,
                })),
              ]}
            />

            {selected.length > 0 ? (
              <div className="file-bulkbar">
                <span>已选 {selected.length} 项</span>
                <Space size={8}>
                  <Button
                    size="small"
                    icon={<DownloadOutlined />}
                    onClick={() => void handleBulkDownload(selectedNodes)}
                  >
                    批量下载
                  </Button>
                  <Popconfirm
                    title={`删除选中的 ${selected.length} 项？`}
                    description="目录里的内容会一起删掉，删了找不回来"
                    okText="删除"
                    okButtonProps={{ danger: true }}
                    cancelText="取消"
                    onConfirm={() => void handleBulkDelete(selectedNodes)}
                  >
                    <Button size="small" danger icon={<DeleteOutlined />}>
                      批量删除
                    </Button>
                  </Popconfirm>
                </Space>
                <Button size="small" type="text" onClick={() => setSelected([])}>
                  取消选择
                </Button>
              </div>
            ) : null}

            {view === 'list' ? (
              <>
                <div className="file-head">
                  <Checkbox
                    checked={allSelected}
                    indeterminate={selected.length > 0 && !allSelected}
                    onChange={(event) =>
                      setSelected(event.target.checked ? items.map((item) => item.id) : [])
                    }
                  />
                  <button
                    type="button"
                    className="file-head__sort file-head__sort--name"
                    onClick={() => toggleSort('name')}
                  >
                    文件名
                    <SortCaret active={sortKey === 'name'} order={sortOrder} />
                  </button>
                  <button
                    type="button"
                    className="file-head__sort file-head__sort--size"
                    onClick={() => toggleSort('size')}
                  >
                    大小
                    <SortCaret active={sortKey === 'size'} order={sortOrder} />
                  </button>
                  <button
                    type="button"
                    className="file-head__sort file-head__sort--time"
                    onClick={() => toggleSort('updated_at')}
                  >
                    修改时间
                    <SortCaret active={sortKey === 'updated_at'} order={sortOrder} />
                  </button>
                  <span style={{ width: 40, flexShrink: 0 }} />
                  <Typography.Text
                    type="secondary"
                    style={{
                      fontSize: 12,
                      whiteSpace: 'nowrap',
                      flexShrink: 0,
                      width: COUNT_WIDTH,
                      textAlign: 'right',
                    }}
                  >
                    已全部加载，共 {items.length} 个
                  </Typography.Text>
                </div>

                <div>
                  {items.length === 0 ? (
                    <Empty
                      image={Empty.PRESENTED_IMAGE_SIMPLE}
                      description={
                        keyword ? '没有匹配的文件' : '这个目录还是空的'
                      }
                      style={{ padding: '32px 0' }}
                    />
                  ) : (
                    items.map((node) => (
                      <div
                        key={node.id}
                        className={`file-row${selected.includes(node.id) ? ' file-row--selected' : ''}`}
                        onClick={() => toggleSelect(node.id)}
                        onDoubleClick={() => openNode(node)}
                      >
                        <Checkbox
                          checked={selected.includes(node.id)}
                          onClick={(event) => event.stopPropagation()}
                          onChange={() => toggleSelect(node.id)}
                        />
                        <FileIcon kind={node.kind} />
                        <span className="file-row__name" title={node.name}>
                          {node.name}
                        </span>
                        <span className="file-row__meta file-row__meta--size">
                          {node.kind === 'FOLDER' ? '—' : formatSize(node.size_bytes)}
                        </span>
                        <span className="file-row__meta file-row__meta--time">
                          {formatTime(node.updated_at)}
                        </span>
                        <span style={{ width: 40, textAlign: 'right', flexShrink: 0 }}>
                          <Dropdown menu={{ items: menuOf(node) }} trigger={['click']}>
                            <Button
                              type="text"
                              size="small"
                              icon={<MoreOutlined />}
                              onClick={(event) => event.stopPropagation()}
                            />
                          </Dropdown>
                        </span>
                        {/* 行尾留白要和表头的计数等宽——否则表头的大小列
                            与行里的大小值对不齐 */}
                        <span className="file-row__tail" />
                      </div>
                    ))
                  )}
                </div>
              </>
            ) : (
              <>
                <div className="file-head">
                  <Checkbox
                    checked={allSelected}
                    indeterminate={selected.length > 0 && !allSelected}
                    onChange={(event) =>
                      setSelected(event.target.checked ? items.map((item) => item.id) : [])
                    }
                  />
                  <button
                    type="button"
                    className="file-head__sort"
                    onClick={() => toggleSort('name')}
                  >
                    文件名
                    <SortCaret active={sortKey === 'name'} order={sortOrder} />
                  </button>
                  <Typography.Text type="secondary" style={{ fontSize: 12, marginLeft: 'auto' }}>
                    已全部加载，共 {items.length} 个
                  </Typography.Text>
                </div>
                <div className="file-grid">
                  {items.map((node) => (
                    <div
                      key={node.id}
                      className={`file-card${selected.includes(node.id) ? ' file-card--selected' : ''}`}
                      onClick={() => toggleSelect(node.id)}
                      onDoubleClick={() => openNode(node)}
                    >
                      <FileIcon kind={node.kind} />
                      <span className="file-card__name">{node.name}</span>
                      <span className="file-row__meta">
                        {node.kind === 'FOLDER' ? '目录' : formatSize(node.size_bytes)}
                      </span>
                      <Dropdown menu={{ items: menuOf(node) }} trigger={['click']}>
                        <Button
                          type="text"
                          size="small"
                          icon={<MoreOutlined />}
                          onClick={(event) => event.stopPropagation()}
                        />
                      </Dropdown>
                    </div>
                  ))}
                </div>
                {items.length === 0 ? (
                  <Empty
                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                    description={keyword ? '没有匹配的文件' : '这个目录还是空的'}
                    style={{ padding: '32px 0' }}
                  />
                ) : null}
              </>
            )}

            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              单击选中、双击打开；目录双击进入，文件双击下载。删除目录会连里面的内容一起删。
            </Typography.Text>
          </div>
        </div>
      )}

      <Modal
        open={folderOpen}
        title="新建目录"
        okText="创建"
        cancelText="取消"
        onCancel={() => setFolderOpen(false)}
        onOk={() => void handleCreateFolder()}
        confirmLoading={createFolder.isPending}
      >
        <Input
          autoFocus
          placeholder="目录名"
          value={folderName}
          onChange={(event) => setFolderName(event.target.value)}
          onPressEnter={() => void handleCreateFolder()}
        />
      </Modal>

      <Modal
        open={Boolean(renameTarget)}
        title="重命名"
        okText="保存"
        cancelText="取消"
        onCancel={() => setRenameTarget(null)}
        onOk={() => void handleRename()}
        confirmLoading={renameFile.isPending}
      >
        <Input
          autoFocus
          value={renameValue}
          onChange={(event) => setRenameValue(event.target.value)}
          onPressEnter={() => void handleRename()}
        />
      </Modal>
    </Page>
  )
}

/** 排序箭头。没排的那列是灰的——**一眼看得出当前按什么排**。 */
function SortCaret({ active, order }: { active: boolean; order: SortOrder }) {
  return (
    <span style={{ display: 'inline-flex', flexDirection: 'column', lineHeight: 0 }}>
      <span
        style={{
          fontSize: 8,
          color: active ? 'var(--brand-500)' : 'var(--text-tertiary)',
          transform: order === 'asc' ? 'none' : 'rotate(180deg)',
          opacity: active ? 1 : 0.5,
        }}
      >
        ▲
      </span>
      <span
        style={{
          fontSize: 8,
          color: active ? 'var(--brand-500)' : 'var(--text-tertiary)',
          opacity: active ? 0.35 : 0.5,
        }}
      >
        ▼
      </span>
    </span>
  )
}
