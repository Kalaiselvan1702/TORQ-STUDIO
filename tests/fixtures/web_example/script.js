// script.js – To-Do List functionality

// DOM Elements
const taskForm = document.getElementById('task-form');
const taskInput = document.getElementById('task-input');
const taskList = document.getElementById('task-list');
const filters = document.querySelectorAll('.filters__btn');
const pendingCount = document.getElementById('pending-count');
const clearCompletedBtn = document.getElementById('clear-completed');

// LocalStorage key
const STORAGE_KEY = 'todo-tasks';

let tasks = [];
let currentFilter = 'all'; // all | active | completed

// Load tasks from LocalStorage
function loadTasks() {
  const stored = localStorage.getItem(STORAGE_KEY);
  if (stored) {
    try {
      tasks = JSON.parse(stored);
    } catch (e) {
      console.error('Failed to parse stored tasks', e);
      tasks = [];
    }
  }
}

// Save tasks to LocalStorage
function saveTasks() {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(tasks));
}

// Render tasks based on current filter
function renderTasks() {
  // Clear list
  taskList.innerHTML = '';

  const filtered = tasks.filter(task => {
    if (currentFilter === 'active') return !task.completed;
    if (currentFilter === 'completed') return task.completed;
    return true; // all
  });

  filtered.forEach(task => {
    const li = document.createElement('li');
    li.className = 'task-item';
    li.dataset.id = task.id;

    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.checked = task.completed;
    checkbox.className = 'task-item__checkbox';
    checkbox.addEventListener('change', toggleTask);

    const span = document.createElement('span');
    span.className = 'task-item__text';
    span.textContent = task.text;
    if (task.completed) span.classList.add('is-completed');

    const deleteBtn = document.createElement('button');
    deleteBtn.className = 'task-item__delete';
    deleteBtn.textContent = '✕';
    deleteBtn.addEventListener('click', deleteTask);

    li.appendChild(checkbox);
    li.appendChild(span);
    li.appendChild(deleteBtn);
    taskList.appendChild(li);
  });

  updatePendingCount();
}

function updatePendingCount() {
  const pending = tasks.filter(t => !t.completed).length;
  pendingCount.textContent = `${pending} pending`;
}

function addTask(e) {
  e.preventDefault();
  const text = taskInput.value.trim();
  if (!text) return;
  const newTask = {
    id: Date.now().toString(),
    text,
    completed: false,
  };
  tasks.push(newTask);
  taskInput.value = '';
  saveTasks();
  renderTasks();
}

function toggleTask(e) {
  const li = e.target.closest('li');
  const id = li.dataset.id;
  const task = tasks.find(t => t.id === id);
  if (task) {
    task.completed = e.target.checked;
    saveTasks();
    renderTasks();
  }
}

function deleteTask(e) {
  const li = e.target.closest('li');
  const id = li.dataset.id;
  tasks = tasks.filter(t => t.id !== id);
  saveTasks();
  renderTasks();
}

function setFilter(e) {
  filters.forEach(btn => btn.classList.remove('is-active'));
  e.target.classList.add('is-active');
  currentFilter = e.target.dataset.filter;
  renderTasks();
}

function clearCompleted() {
  tasks = tasks.filter(t => !t.completed);
  saveTasks();
  renderTasks();
}

// Event listeners
taskForm.addEventListener('submit', addTask);
filters.forEach(btn => btn.addEventListener('click', setFilter));
clearCompletedBtn.addEventListener('click', clearCompleted);

// Initial load
loadTasks();
renderTasks();
