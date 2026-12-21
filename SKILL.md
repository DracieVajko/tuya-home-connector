---
name: tuya-home
description: See and control the user's Tuya / Smart Life devices - lights, plugs, air conditioners, sensors, curtains - by home and room, reading live state and changing switches, brightness, temperature and modes. Use whenever the user asks what is on, how warm a room is, or wants a device switched or adjusted.
---

# Tuya Home

The `tuya-home-connector` plugin exposes the user's Tuya / Smart Life account as
`*_device` / `*_homes` tools through Cindy or any MCP client.

## When to use

- "What is turned on?", "how warm is the living room?", "turn off the desk light".
- The user mentions Tuya, Smart Life, a plug, a bulb, an air conditioner, a curtain
  or a sensor.

## Tools

**Reading**

| Tool | Use it for |
|---|---|
| `list_devices` | Homes, rooms and devices as a compact tree, with online status. Start here. |
| `list_homes` | Homes and their rooms, when the question is where a device is. |
| `get_device` | One device's current property values, plus the properties it accepts with type and allowed range. |
| `tuya_status` | Diagnostic: which data centre was detected for the key, whether it was accepted. Use when calls fail. |

**Changing**

| Tool | Use it for |
|---|---|
| `set_device` | Change properties on one device. Values are validated against the device's own model first. |
| `rename_device` | Renames what the user sees in the Tuya app too - only when they ask for it. |

**Advanced (off by default)**

`create_room`, `assign_device_room`, `remove_device` refuse unless the user enabled
home-structure tools in the plugin settings. Do not try to work around a refusal.

## Workflow

1. `list_devices` to find the device id and what it supports.
2. `get_device` before changing anything - it lists the accepted properties and ranges.
3. `set_device` with only the properties you mean to change.

## Cautions

- These are physical devices in someone's home: change only what the user asked for,
  one device at a time, and report what you actually set.
- Never invent a property or a value outside the allowed range - `get_device` gives both.
- If a call fails, `tuya_status` first; a wrong data centre or an expired key is the
  usual cause.
