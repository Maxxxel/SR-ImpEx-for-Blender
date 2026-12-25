# DrwResourceMeta<a id="drwresourcemeta"></a>

Stores the resource class tag and authoring UUID string attached to a DRS resource.

---

## Overview

- **Purpose:** Records a numeric `ResourceClass` (`CDrwResource::GetClass()`) and an authoring identifier string (`AuthoringUUID`).
- **Where it appears:** Present in almost all mesh-based DRS assets (`CDspMeshFile` models).
- **Engine impact:** Retail `BattleForge.exe` only reads `version == 1` (`sub eax, 1; jne skip`), stores `ResourceClass` on `CDrwResource`, and immediately frees/discards `AuthoringUUID` after reading it. `GetClass()` is unused across retail binaries, and any `version != 1` payload is skipped by the engine without error.

---

## Structure<a id="drwresourcemeta-struct"></a>

### Version 1 (standard retail layout)

| Field | Type | Description |
| :---- | :--- | :---------- |
| `version` | `uint32` | `1` |
| `resource_class` (`unknown`) | `uint32` | Value returned by `CDrwResource::GetClass()` (commonly `0` or `1`) |
| `length` | `uint32` | Byte length of `hash` |
| `hash` | `bytes` | Authoring UUID / identifier string (raw UTF-8/bytes) |

### Version 0 (legacy layout)

| Field | Type | Description |
| :---- | :--- | :---------- |
| `version` | `uint32` | `0` |
| `length` | `uint32` | Byte length of `hash` (no `resource_class` field precedes it) |
| `hash` | `bytes` | Authoring UUID string |

Some shipped community assets contain 12 all-zero bytes (`version = 0`, `length = 0`, plus 4 trailing zero bytes) or non-0/1 versions (e.g. `65537 = 0x00010001` in `unit_forest_elder_promo.drs`). `DRS.read()` preserves both trailing padding and opaque non-0/1 payloads losslessly, matching retail `BattleForge.exe` which skips non-v1 headers without failing.

---

## Validation Rules

| Rule | Why |
| :--- | :--- |
| `version == 1` for new exports | Matches the retail reader branch |
| `length` matches byte length of `hash` | Prevents truncated or shifted reads |

---

## Cross-References

- **Header / Nodes:** [Header](../drs/header.md#nodeinformation)
- **Glossary:** `DrwResourceMeta = -183033339 (0xF5172205)` — [Glossary → MagicValues](../glossary.md#magicvalues)
