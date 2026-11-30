import { describe, it, expect, vi, beforeEach } from "vitest";

// ElMessage 为 UI 副作用，单元测试中打桩
vi.mock("element-plus", () => ({
  ElMessage: { error: vi.fn() },
}));

import { undoRedoManager, type UndoCommand } from "../undoRedoManager";

const makeCommand = (label = "test") => {
  const undo = vi.fn().mockResolvedValue(undefined);
  const redo = vi.fn().mockResolvedValue(undefined);
  return { label, undo, redo } as UndoCommand & {
    undo: ReturnType<typeof vi.fn>;
    redo: ReturnType<typeof vi.fn>;
  };
};

describe("undoRedoManager", () => {
  beforeEach(() => {
    undoRedoManager.clear();
  });

  it("push 后 canUndo 为 true、canRedo 为 false", () => {
    undoRedoManager.push(makeCommand());
    expect(undoRedoManager.state.canUndo).toBe(true);
    expect(undoRedoManager.state.canRedo).toBe(false);
  });

  it("undo 执行命令的 undo 并转入重做栈", async () => {
    const cmd = makeCommand();
    undoRedoManager.push(cmd);
    await undoRedoManager.undo();
    expect(cmd.undo).toHaveBeenCalledTimes(1);
    expect(undoRedoManager.state.canUndo).toBe(false);
    expect(undoRedoManager.state.canRedo).toBe(true);
  });

  it("redo 执行命令的 redo 并回到撤销栈", async () => {
    const cmd = makeCommand();
    undoRedoManager.push(cmd);
    await undoRedoManager.undo();
    await undoRedoManager.redo();
    expect(cmd.redo).toHaveBeenCalledTimes(1);
    expect(undoRedoManager.state.canUndo).toBe(true);
    expect(undoRedoManager.state.canRedo).toBe(false);
  });

  it("新命令 push 后清空重做栈", async () => {
    undoRedoManager.push(makeCommand("a"));
    await undoRedoManager.undo();
    expect(undoRedoManager.state.canRedo).toBe(true);
    undoRedoManager.push(makeCommand("b"));
    expect(undoRedoManager.state.canRedo).toBe(false);
  });

  it("undo 执行失败的命令不进入重做栈", async () => {
    const cmd = makeCommand();
    cmd.undo.mockRejectedValue(new Error("boom"));
    undoRedoManager.push(cmd);
    await undoRedoManager.undo();
    expect(undoRedoManager.state.canUndo).toBe(false);
    expect(undoRedoManager.state.canRedo).toBe(false);
  });

  it("命令栈超过 50 条时丢弃最旧命令", async () => {
    for (let i = 0; i < 55; i++) {
      undoRedoManager.push(makeCommand(`cmd-${i}`));
    }
    // 全部撤销后可撤销次数应为 50（首条被丢弃的 5 条不在栈内）
    let undoCount = 0;
    while (undoRedoManager.state.canUndo) {
      await undoRedoManager.undo();
      undoCount++;
      // 防御：避免假死循环
      if (undoCount > 60) throw new Error("超出预期撤销次数");
    }
    expect(undoCount).toBe(50);
  });

  it("clear 同时清空撤销栈与重做栈", async () => {
    undoRedoManager.push(makeCommand());
    await undoRedoManager.undo();
    undoRedoManager.clear();
    expect(undoRedoManager.state.canUndo).toBe(false);
    expect(undoRedoManager.state.canRedo).toBe(false);
  });
});
