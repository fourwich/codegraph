import { execFile } from "child_process";
import { promisify } from "util";
import type { IndexResult, WhyResult } from "./types";

const execFileAsync = promisify(execFile);

export async function runWhy(
  cliPath: string,
  file: string,
  line: number,
  workspace?: string
): Promise<WhyResult> {
  const args = ["why", `${file}:${line}`, "--json", "--explain"];
  if (workspace) args.push("--root", workspace);
  let stdout: string;
  try {
    ({ stdout } = await execFileAsync(cliPath, args, {
      cwd: workspace,
      windowsHide: true,
      maxBuffer: 8 * 1024 * 1024,
      timeout: 30000,
      encoding: "utf8",
    }));
  } catch (error) {
    const failure = error as { code?: number; stdout?: string };
    if (failure.code !== 1 || !failure.stdout) throw error;
    stdout = failure.stdout;
  }
  const result: WhyResult = JSON.parse(stdout);
  if (!Array.isArray(result.decisions)) throw new Error(result.error || "Invalid CLI response");
  return result;
}

export async function runIndex(cliPath: string, workspace: string): Promise<IndexResult> {
  const { stdout } = await execFileAsync(cliPath, ["index", workspace, "--json"], {
    cwd: workspace,
    windowsHide: true,
    maxBuffer: 16 * 1024 * 1024,
    encoding: "utf8",
  });
  return JSON.parse(stdout) as IndexResult;
}

export async function readCommit(workspace: string, sha: string): Promise<string> {
  const { stdout } = await execFileAsync("git", ["show", "--no-ext-diff", "--no-textconv", sha], {
    cwd: workspace, windowsHide: true, maxBuffer: 4 * 1024 * 1024, timeout: 30000, encoding: "utf8",
  });
  return stdout;
}
