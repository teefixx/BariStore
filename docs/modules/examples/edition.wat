(module
  (memory (export "memory") 1 1)
  (data (i32.const 32768) "{\"message\":\"Choose Notes Edition under Advanced.\"}")
  (data (i32.const 33000) "{\"changes\":{\"resources\":{\"edition.txt\":\"Notes Edition\"}}}")
  (func (export "run") (param i32) (result i32)
    ;; This tiny example checks the first letter of the event.
    ;; Use a JSON parser for more complex input.
    i32.const 10 i32.load8_u i32.const 99 i32.eq
    if (result i32)
      i32.const 0 i32.const 32768 i32.const 50 memory.copy
      i32.const 50
    else
      i32.const 0 i32.const 33000 i32.const 57 memory.copy
      i32.const 57
    end))
