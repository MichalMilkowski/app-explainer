// Turns items into the lines the CLI prints.
export function formatItem(item) {
  return `${item.done ? "[x]" : "[ ]"} #${item.id} ${item.title}`;
}

export const formatAll = (items) => items.map(formatItem).join("\n");
