(module
  (import "baristore" "call" (func $call (param i32 i32 i32 i32) (result i32)))
  (import "baristore" "take" (func $take (param i32 i32) (result i32)))
  (memory (export "memory") 1 16)
  (data (i32.const 1024) "{\"op\":\"devices\"}")
  (data (i32.const 1100) "{\"op\":\"device_refresh\",\"device\":\"................\"}")
  (data (i32.const 1200) "{\"message\":\"Every device was asked to refresh.\"}")
  (data (i32.const 1300) "{\"message\":\"Pair a device first.\"}")
  (data (i32.const 1400) "\"id\": \"")
  ;; Whether the text "id": " is at $at.
  (func $found (param $at i32) (result i32) (local $n i32)
    loop $next
      local.get $at local.get $n i32.add i32.load8_u
      i32.const 1400 local.get $n i32.add i32.load8_u
      i32.ne
      if
        i32.const 0 return
      end
      local.get $n i32.const 1 i32.add local.tee $n
      i32.const 7 i32.lt_u
      br_if $next
    end
    i32.const 1)
  ;; Asks for the devices of this module, then has each refreshed. One that does not answer is left for the next time.
  ;; Use a JSON parser for more than an identifier.
  (func (export "run") (param i32) (result i32) (local $at i32) (local $end i32) (local $count i32)
    i32.const 1024 i32.const 16 i32.const 0 i32.const 0 call $call
    local.tee $end
    i32.const 0 i32.lt_s
    local.get $end i32.const 60000 i32.gt_s
    i32.add
    if
      unreachable
    end
    i32.const 4096 local.get $end call $take drop
    i32.const 4096 local.set $at
    local.get $end i32.const 4096 i32.add local.set $end
    block $done
      loop $next
        local.get $at local.get $end i32.ge_u br_if $done
        local.get $at call $found
        if
          i32.const 1133 local.get $at i32.const 7 i32.add i32.const 16 memory.copy
          i32.const 1100 i32.const 51 i32.const 0 i32.const 0 call $call drop
          local.get $count i32.const 1 i32.add local.set $count
        end
        local.get $at i32.const 1 i32.add local.set $at
        br $next
      end
    end
    local.get $count
    if (result i32)
      i32.const 0 i32.const 1200 i32.const 48 memory.copy
      i32.const 48
    else
      i32.const 0 i32.const 1300 i32.const 34 memory.copy
      i32.const 34
    end))
