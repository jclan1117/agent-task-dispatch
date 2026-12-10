# Material packs

A pack rule copies one project folder into a workspace's materials, leaving out what the helper must not see and redacting passages you name. Use one when you hand the same project to helpers more than once: you screen the folder once, write down what to leave out, and every later copy follows the same rule.

Run it with `dispatch pack <task> <rule>`. It deletes `materials/<dest>` in that workspace and copies the folder again, then prints a change list to paste into the brief's "Known facts, with sources" section.

## Where rules live

One JSON file per project in `packs_dir` (default `<workspace_root>/_control/packs`). `<rule>` is the file name without `.json`. `source` paths are relative to `pack_source_root` (default your home folder).

## Fields

| Field | What it holds |
|---|---|
| `source` | The project folder, relative to `pack_source_root`. Must stay inside it. |
| `dest` | The folder name under the workspace's `materials`. Must stay inside `materials`. |
| `exclude` | Patterns to leave out. `name/` leaves out every folder with that name; `a/b/` leaves out that one folder; `a/b.md` leaves out that one file; anything else is matched against file names, so `*.pdf` works. |
| `samples` | `{"folder": ["file", …]}`: files to copy even though their folder is excluded. Packing stops if one is missing. |
| `transforms` | Edits made to the copies. `{"type": "replace", "file": …, "old": …, "new": …}` replaces text; `{"type": "drop_block", "file": …, "start": …}` removes each line that starts with `start` together with the `>` lines under it. Packing stops if the text is not found, because the rule is probably out of date. |
| `change_list` | What the rule removes or changes, in a sentence or two, for the brief. |
| `screened` | The date you last looked through the source folder. |
| `known` | The top-level items in `source` when you screened it. |

## When the folder changes

Packing stops when `source` has a top-level item that is neither in `known` nor excluded. Look at the new item, add it to `known` or `exclude`, update `screened`, and pack again. File dates are not used for this, because editors and sync tools rewrite them.

Links inside `source` that point outside it are not copied; the output lists them.

## Example

```json
{
  "source": "projects/shop-app",
  "dest": "shop-app",
  "exclude": [".git/", "node_modules/", "secrets/", "*.env"],
  "samples": {"secrets": ["README.md"]},
  "transforms": [{"type": "replace", "file": "docs/team.md", "old": "Jane Doe", "new": "[a team member]"}],
  "change_list": "Left out secrets/ except its README; replaced a team member's name in docs/team.md.",
  "screened": "2026-12-01",
  "known": ["docs", "src", "secrets", "package.json", "README.md"]
}
```
