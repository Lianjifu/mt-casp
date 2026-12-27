/**
 * 文件管理。
 *
 * **左边是目录树，右边是当前目录**——跟文件管理器一个心智模型，
 * 用户不用学"面包屑 + 列表"那套。
 *
 * **目录逐层懒加载**：一次把整棵树端上来，节点一多就渲染不动；
 * 展开哪个节点才去拉哪一层的子项。
 */

import {
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  FileOutlined,
  FolderOpenOutlined,
  FolderOutlined,
  PlusOutlined,
  ReloadOutlined,
  UploadOutlined,
} from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import {
  App,
  Breadcrumb,
  Button,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tooltip,
  Tree,
  Typography,
  Upload,
} from 'antd'
import type { TableColumnsType, TreeDataNode } from 'antd'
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
  }, [projectId])

  const loadChildren = useCallback(
    async (key: string) => {
      if (!projectId) {
        return
      }
      const parentId = key === ROOT_KEY ? undefined : key
      const children = await fetchProjectFiles(projectId, { parent_id: parentId })
      const nodes: TreeDataNode[] = children.map((item) => ({
        key: item.id,
        title: item.name,
        isLeaf: item.kind === 'FILE',
        icon: item.kind === 'FOLDER' ? <FolderOutlined /> : <FileOutlined />,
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
  // 用户可能从表格点进子目录，那条路径没在目录树里展开过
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

  function refreshTree(): void {
    if (!projectId) {
      return
    }
    void client.invalidateQueries({ queryKey: ['project-files', projectId] })
    void loadChildren(ROOT_KEY)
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
      window.open(url, '_blank')
    } catch (error) {
      message.error(error instanceof Error ? error.message : '取下载地址失败')
    }
  }

  const columns: TableColumnsType<ProjectFileNode> = [
    {
      title: '名称',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <a
          onClick={(event) => {
            event.stopPropagation()
            if (record.kind === 'FOLDER') {
              setCurrentId(record.id)
            } else {
              void handleDownload(record)
            }
          }}
        >
          {record.kind === 'FOLDER' ? (
            <FolderOutlined style={{ marginRight: 6, color: 'var(--brand-500)' }} />
          ) : (
            <FileOutlined style={{ marginRight: 6, color: 'var(--text-tertiary)' }} />
          )}
          {value}
        </a>
      ),
    },
    {
      title: '类型',
      dataIndex: 'kind',
      key: 'kind',
      width: 100,
      render: (value: string) => (value === 'FOLDER' ? '目录' : '文件'),
    },
    {
      title: '大小',
      dataIndex: 'size_bytes',
      key: 'size_bytes',
      width: 120,
      render: (value: number, record) => (record.kind === 'FOLDER' ? '—' : formatSize(value)),
    },
    {
      title: '修改时间',
      dataIndex: 'updated_at',
      key: 'updated_at',
      width: 200,
      render: (value: string | null) => formatTime(value),
    },
    {
      title: '操作',
      key: 'actions',
      width: 160,
      render: (_value, record) => (
        <Space size={4} onClick={(event) => event.stopPropagation()}>
          {record.kind === 'FILE' ? (
            <Tooltip title="下载">
              <Button
                type="text"
                size="small"
                icon={<DownloadOutlined />}
                onClick={() => void handleDownload(record)}
              />
            </Tooltip>
          ) : null}
          <Tooltip title="重命名">
            <Button
              type="text"
              size="small"
              icon={<EditOutlined />}
              onClick={() => {
                setRenameTarget(record)
                setRenameValue(record.name)
              }}
            />
          </Tooltip>
          <Popconfirm
            title="确认删除？"
            description={
              record.kind === 'FOLDER' ? '目录里的内容会一起删掉' : '文件会被永久删除'
            }
            onConfirm={() => void handleDelete(record)}
          >
            <Button type="text" size="small" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ]

  const projectOptions = projectItems.map((item) => ({
    value: item.id,
    label: item.name,
  }))

  return (
    <Page
      title="文件管理"
      description="按项目组织的文件目录：建目录、传文件、下载与重命名"
      actions={
        <Space>
          <Button
            icon={<ReloadOutlined />}
            onClick={() => {
              void client.invalidateQueries({ queryKey: ['project-files', projectId] })
              refreshTree()
            }}
          >
            刷新
          </Button>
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
        </>
      }
      bare
    >
      {!projectId ? (
        <div className="app-card" style={{ padding: 24 }}>
          <EmptyState description="先选一个项目，再管理它的文件" />
        </div>
      ) : (
        <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start' }}>
          <div className="app-card" style={{ width: 240, flexShrink: 0, padding: 12 }}>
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
              defaultExpandAll
              blockNode
            />
          </div>
          <div className="app-card" style={{ flex: 1, minWidth: 0 }}>
            <Breadcrumb
              style={{ marginBottom: 12 }}
              items={[
                { title: <a onClick={() => setCurrentId(null)}>根目录</a> },
                ...trail.map((item) => ({
                  title: <a onClick={() => setCurrentId(item.id)}>{item.name}</a>,
                })),
              ]}
            />
            <Table<ProjectFileNode>
              rowKey="id"
              size="small"
              columns={columns}
              dataSource={current.data ?? []}
              loading={current.isLoading}
              pagination={false}
              locale={{
                emptyText: (
                  <EmptyState
                    description={keyword ? '没有匹配的文件' : '这个目录还是空的'}
                    filtered={Boolean(keyword)}
                    onClearFilters={() => setKeyword('')}
                  />
                ),
              }}
            />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              点击目录进入，点击文件直接下载；删除目录会连里面的内容一起删。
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
