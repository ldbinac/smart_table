import { reactive } from 'vue'
import { ElMessage } from 'element-plus'

/**
 * 撤销/重做命令（前端命令栈，参照多维表格产品的通用模式）。
 *
 * 每条命令封装一次数据变更的 undo / redo 两个逆操作；
 * 命令内部自行负责调用数据服务并在完成后刷新表格数据。
 */
export interface UndoCommand {
  /** 命令类型标签，如 'cell-edit' / 'record-create' / 'record-delete' */
  label: string
  undo(): Promise<void>
  redo(): Promise<void>
}

const MAX_STACK_SIZE = 50

class UndoRedoManager {
  private undoStack: UndoCommand[] = []
  private redoStack: UndoCommand[] = []

  /** 响应式状态，供按钮禁用态绑定 */
  readonly state = reactive({
    canUndo: false,
    canRedo: false,
  })

  private syncState() {
    this.state.canUndo = this.undoStack.length > 0
    this.state.canRedo = this.redoStack.length > 0
  }

  /** 压入新命令；新变更会使重做栈失效 */
  push(cmd: UndoCommand) {
    this.undoStack.push(cmd)
    if (this.undoStack.length > MAX_STACK_SIZE) {
      this.undoStack.shift()
    }
    this.redoStack = []
    this.syncState()
  }

  async undo() {
    const cmd = this.undoStack.pop()
    if (!cmd) return
    try {
      await cmd.undo()
    } catch (error) {
      console.error(`[undoRedoManager] undo(${cmd.label}) 失败:`, error)
      ElMessage.error(String((error as Error)?.message || error))
      // 执行失败的命令不再入重做栈
      this.syncState()
      return
    }
    this.redoStack.push(cmd)
    this.syncState()
  }

  async redo() {
    const cmd = this.redoStack.pop()
    if (!cmd) return
    try {
      await cmd.redo()
    } catch (error) {
      console.error(`[undoRedoManager] redo(${cmd.label}) 失败:`, error)
      ElMessage.error(String((error as Error)?.message || error))
      this.syncState()
      return
    }
    this.undoStack.push(cmd)
    this.syncState()
  }

  /** 清空双栈（切换表格/视图时调用，避免跨表误撤销） */
  clear() {
    this.undoStack = []
    this.redoStack = []
    this.syncState()
  }
}

export const undoRedoManager = new UndoRedoManager()
