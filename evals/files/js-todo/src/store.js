// Keeps the to-do items in memory; a class so tests can create a fresh one each time.
export class TodoStore {
  constructor() {
    this.items = [];
    this.nextId = 1;
  }

  add(title) {
    const item = { id: this.nextId++, title, done: false };
    this.items.push(item);
    return item;
  }

  complete(id) {
    const item = this.items.find((i) => i.id === id);
    if (!item) throw new Error(`no item ${id}`);
    item.done = true;
    return item;
  }

  pending() {
    return this.items.filter((i) => !i.done);
  }
}
