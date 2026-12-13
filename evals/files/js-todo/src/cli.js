import { TodoStore } from "./store.js";
import { formatAll } from "./format.js";

// Adds every argument as an item, completes the first one, and prints the list.
export function main(args) {
  const store = new TodoStore();
  args.forEach((title) => store.add(title));
  if (store.items.length) store.complete(1);
  return formatAll(store.items);
}

console.log(main(process.argv.slice(2)));
