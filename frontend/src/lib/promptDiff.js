function tokenize(text) {
  return String(text || "")
    .replace(/\s+/g, " ")
    .trim()
    .split(/(\s+)/)
    .filter((part) => part.length > 0);
}

export function diffPrompts(originalPrompt, optimizedPrompt) {
  const originalTokens = tokenize(originalPrompt);
  const optimizedTokens = tokenize(optimizedPrompt);
  const rows = originalTokens.length;
  const cols = optimizedTokens.length;

  if (rows === 0 && cols === 0) {
    return [];
  }

  const table = Array.from({ length: rows + 1 }, () => Array(cols + 1).fill(0));
  for (let row = rows - 1; row >= 0; row -= 1) {
    for (let col = cols - 1; col >= 0; col -= 1) {
      table[row][col] = originalTokens[row] === optimizedTokens[col]
        ? table[row + 1][col + 1] + 1
        : Math.max(table[row + 1][col], table[row][col + 1]);
    }
  }

  const segments = [];
  let row = 0;
  let col = 0;

  const pushSegment = (type, value) => {
    if (!value) return;
    const last = segments[segments.length - 1];
    if (last && last.type === type) {
      last.text += value;
      return;
    }
    segments.push({ type, text: value });
  };

  while (row < rows && col < cols) {
    if (originalTokens[row] === optimizedTokens[col]) {
      pushSegment("same", originalTokens[row]);
      row += 1;
      col += 1;
      continue;
    }

    if (table[row + 1][col] >= table[row][col + 1]) {
      pushSegment("remove", originalTokens[row]);
      row += 1;
    } else {
      pushSegment("add", optimizedTokens[col]);
      col += 1;
    }
  }

  while (row < rows) {
    pushSegment("remove", originalTokens[row]);
    row += 1;
  }

  while (col < cols) {
    pushSegment("add", optimizedTokens[col]);
    col += 1;
  }

  return segments;
}
