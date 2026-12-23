(module
  ;; BariStore's one door: a request as JSON (and bytes with it), then its answer, taken in pieces of any size.
  (import "baristore" "call" (func $call (param i32 i32 i32 i32) (result i32)))
  (import "baristore" "take" (func $take (param i32 i32) (result i32)))
  (memory (export "memory") 1 1)
  (data (i32.const 1024) "{\"op\":\"info\"}")
  (data (i32.const 1536) "{\"op\":\"stage\",\"text\":\"Adding the notebook\",\"percent\":40}")
  (data (i32.const 2048) "{\"op\":\"write\",\"path\":\"Notebook/welcome.txt\",\"asset\":\"welcome.txt\"}")
  (data (i32.const 2560) "{\"op\":\"info\",\"set\":{\"UIFileSharingEnabled\":true}}")
  (data (i32.const 3072) "{\"op\":\"stage\",\"text\":\"Finishing\",\"percent\":100}")
  (data (i32.const 3584) "{\"changes\":{\"rename\":\"Notes Workshop\"}}")
  ;; What the button "Write a first note" does.
  (data (i32.const 4096) "{\"op\":\"document_write\",\"path\":\"Notebook/first.txt\"}")
  (data (i32.const 4608) "Written by the module.")
  (data (i32.const 5120) "{\"message\":\"A note is in the app's documents.\"}")
  ;; A request that must work: a trap stops the module, and nothing is installed.
  (func $ask (param $at i32) (param $size i32)
    local.get $at local.get $size i32.const 0 i32.const 0 call $call
    i32.const 0 i32.lt_s
    if
      unreachable
    end)
  (func (export "run") (param i32) (result i32)
    ;; The input is {"event":"action",… when a button was pressed, {"event":"process",… when an IPA is worked on.
    i32.const 10 i32.load8_u i32.const 97 i32.eq
    if
      i32.const 4096 i32.const 51 i32.const 4608 i32.const 22 call $call
      i32.const 0 i32.lt_s
      if
        unreachable
      end
      i32.const 0 i32.const 5120 i32.const 47 memory.copy
      i32.const 47 return
    end
    ;; Reads the app's Info.plist, only to show how an answer is taken.
    i32.const 1024 i32.const 13 call $ask
    ;; The user follows each step on the task's square.
    i32.const 1536 i32.const 56 call $ask
    ;; A file of the module's own goes into the app.
    i32.const 2048 i32.const 66 call $ask
    ;; An Info.plist key.
    i32.const 2560 i32.const 49 call $ask
    i32.const 3072 i32.const 47 call $ask
    ;; What is asked of the signing is said at the end.
    i32.const 0 i32.const 3584 i32.const 39 memory.copy
    i32.const 39))
