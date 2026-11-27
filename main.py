import csv
from datetime import date, datetime, timedelta
from decimal import Decimal
import traceback
import os
from pathlib import Path
import sys
import tempfile

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
import pymysql
from PyQt6.QtCore import QDate, QSignalBlocker, Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateEdit, QDialog,
    QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton,
    QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from backend import Hostel, RuleError, STATUSES, METHODS, OPERATIONS
from connection_settings import load_config

ROLE = {'admin': 'Администратор', 'reception': 'Ресепшен'}
ID = Qt.ItemDataRole.UserRole

def unexpected(parent, action, exc):
    log = Path(os.environ.get('LOCALAPPDATA', tempfile.gettempdir())) / 'Hostel' / 'error.log'
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open('a', encoding='utf-8') as file:
            file.write(f'{datetime.now():%Y-%m-%d %H:%M:%S} {action}\n')
            traceback.print_exception(type(exc), exc, exc.__traceback__, file=file)
        details = f'Журнал: {log}'
    except OSError:
        details = f'Тип ошибки: {type(exc).__name__}.'
    QMessageBox.critical(parent, 'Ошибка приложения', f'{action}.\n{details}')

CSS = """
QWidget { font-family: 'Segoe UI'; font-size: 13px; color: #17243b; }
QMainWindow, QDialog { background: #f4f6fb; }
QLabel#title { font-size: 27px; font-weight: 700; color: #15274a; }
QLabel#subtitle { color: #526282; }
QLabel#notice { color: #a33228; }
QPushButton { background: #e6ecf9; border: 1px solid #d5def0; border-radius: 6px; padding: 6px 10px; }
QPushButton:hover { background: #d6e2fc; }
QPushButton:disabled { color: #77869f; background: #edf0f5; }
QPushButton[primary="true"] { background: #264ba3; color: white; border-color: #264ba3; font-weight: 600; }
QLineEdit, QComboBox, QDateEdit, QSpinBox, QDoubleSpinBox { background: white; border: 1px solid #c5d0e4; border-radius: 5px; padding: 5px; min-height: 18px; }
QTableWidget { background: white; alternate-background-color: #f5f8fe; gridline-color: #dde4f0; border: 1px solid #d4ddeb; selection-background-color: #3158ad; selection-color: white; }
QHeaderView::section { background: #e5ecfb; padding: 5px; border: 0; border-right: 1px solid #d4ddeb; font-weight: 600; }
QTabBar::tab { background: #e5eaf5; padding: 9px 16px; }
QTabBar::tab:selected { background: white; color: #264ba3; font-weight: 700; }
"""


def title(text):
    label = QLabel(text)
    label.setObjectName('title')
    return label


def txt(text):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setObjectName('subtitle')
    return label


def btn(label, fn, primary=False):
    button = QPushButton(label)
    button.setProperty('primary', primary)
    button.clicked.connect(lambda: checked(button.window(), fn))
    return button


def combo(items):
    box = QComboBox()
    fill_combo(box, items)
    return box


def fill_combo(box, items):
    previous = box.currentData()
    with QSignalBlocker(box):
        box.clear()
        for label, value in items:
            box.addItem(label, value)
        box.setCurrentIndex(max(0, box.findData(previous)))


def room_types(db):
    return [('Все типы', 0)] + [(item['name'], item['id']) for item in db.list_catalog('room_types')]


def delayed_refresh(parent, refresh):
    timer = QTimer(parent)
    timer.setSingleShot(True)
    timer.setInterval(75)
    timer.timeout.connect(lambda: checked(parent, refresh))
    return timer


def day(value=None):
    widget = QDateEdit()
    widget.setDisplayFormat('dd.MM.yyyy')
    widget.setCalendarPopup(True)
    widget.setDate(QDate(value or date.today()))
    return widget


def getday(widget):
    return widget.date().toPyDate()


def line(value='', limit=150, hide=False):
    widget = QLineEdit(str(value or ''))
    widget.setMaxLength(limit)
    if hide:
        widget.setEchoMode(QLineEdit.EchoMode.Password)
    return widget


def row(*widgets):
    layout = QHBoxLayout()
    for widget in widgets:
        if widget is None:
            layout.addStretch()
        else:
            layout.addWidget(widget)
    return layout


def panel():
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(15, 13, 15, 13)
    return widget, layout


def display(value):
    if value is None:
        return ''
    if isinstance(value, Decimal):
        return f'{value:,.2f}'.replace(',', ' ').replace('.', ',')
    if type(value) is date:
        return value.strftime('%d.%m.%Y')
    if isinstance(value, bool):
        return 'Да' if value else 'Нет'
    return str(value)


class Table(QTableWidget):
    def __init__(self, headers=()):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.verticalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

    def selected(self):
        item = self.item(self.currentRow(), 0)
        if item is None:
            raise RuleError('Выберите строку в таблице.')
        return item.data(ID)

    def fill(self, rows, ids=None):
        selected = self.item(self.currentRow(), 0)
        active = selected.data(ID) if selected else None
        self.setSortingEnabled(False)
        self.clearContents()
        self.setRowCount(len(rows))
        selected_row = None
        for r, values in enumerate(rows):
            ident = ids[r] if ids is not None else r
            for c, value in enumerate(values):
                item = QTableWidgetItem()
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    item.setData(Qt.ItemDataRole.DisplayRole, value)
                elif isinstance(value, Decimal):
                    item = NumericItem(display(value), value)
                elif type(value) is date:
                    item = NumericItem(display(value), value.toordinal())
                else:
                    item.setText(display(value))
                item.setData(ID, ident)
                self.setItem(r, c, item)
            if active is not None and ident == active:
                selected_row = r
        if selected_row is not None:
            self.selectRow(selected_row)
        self.setSortingEnabled(True)


class NumericItem(QTableWidgetItem):
    def __init__(self, text, key):
        super().__init__(text)
        self.key = key

    def __lt__(self, other):
        return self.key < other.key if isinstance(other, NumericItem) else super().__lt__(other)


def confirm(parent, title, text):
    box = QMessageBox(QMessageBox.Icon.Question, title, text, parent=parent)
    accept = box.addButton('Подтвердить', QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton('Отмена', QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() is accept


def checked(parent, fn):
    try:
        return fn()
    except RuleError as error:
        QMessageBox.warning(parent, 'Проверьте данные', str(error))
    except pymysql.err.IntegrityError as error:
        messages = {
            1062: 'Запись с таким документом, номером или логином уже есть.',
            1451: 'Запись используется в других данных. Удаление невозможно.',
            1452: 'Связанная запись не найдена. Обновите список.',
        }
        QMessageBox.warning(parent, 'Ограничение базы данных',
                            messages.get(error.args[0], 'Данные нарушают ограничения базы.'))
    except pymysql.MySQLError as error:
        number = error.args[0] if error.args else ''
        QMessageBox.critical(parent, 'Ошибка MySQL',
                             f'Операция не выполнена. Проверьте подключение и схему базы. Код MySQL: {number}.')
    except OSError as error:
        QMessageBox.warning(parent, 'Ошибка файла', f'Не удалось сохранить файл: {error.strerror or error}')
    except Exception as error:
        unexpected(parent, 'Операция не выполнена', error)


def table_dialog(parent, caption, size, headers, overview=None):
    dialog = QDialog(parent)
    dialog.setWindowTitle(caption)
    dialog.resize(*size)
    layout = QVBoxLayout(dialog)
    if overview is not None:
        layout.addWidget(overview)
    table = Table(headers)
    layout.addWidget(table)
    return dialog, layout, table


def integer_input(minimum, maximum, value):
    field = QSpinBox()
    field.setRange(minimum, maximum)
    field.setValue(value)
    return field


def amount_input(value=0):
    field = QDoubleSpinBox()
    field.setDecimals(2)
    field.setRange(0, 9999999999.99)
    field.setValue(float(value or 0))
    return field


class Form(QDialog):
    def __init__(self, parent, caption, fields, submit):
        super().__init__(parent)
        self.setWindowTitle(caption)
        self.setMinimumWidth(440)
        form = QFormLayout()
        for label, widget in fields:
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText('Сохранить')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('Отмена')
        buttons.rejected.connect(self.reject)
        def finish():
            submit()
            self.accept()
        buttons.accepted.connect(lambda: checked(self, finish))
        layout = QVBoxLayout(self)
        layout.addWidget(title(caption))
        layout.addLayout(form)
        layout.addWidget(buttons)


class Login(QDialog):
    def __init__(self, db_config=None):
        super().__init__()
        self.setWindowTitle('Хостел — вход')
        self.setMinimumWidth(490)
        self.db = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(23, 18, 23, 18)
        layout.addWidget(title('Хостел'))
        layout.addWidget(txt('Учёт номерного фонда и бронирований'))
        f = QFormLayout()
        self.db_config = db_config
        self.login_name = line(limit=60)
        self.password = line(limit=128, hide=True)
        f.addRow('Логин',self.login_name)
        f.addRow('Пароль',self.password)
        layout.addLayout(f)
        self.notice = txt('')
        self.notice.setObjectName('notice')
        layout.addWidget(self.notice)
        enter = btn('Войти',self.enter,True)
        enter.setDefault(True)
        layout.addWidget(enter)
        self.login_name.setFocus()

    def enter(self):
        try:
            db = Hostel(**(self.db_config or load_config()))
            db.login(self.login_name.text(), self.password.text())
        except RuleError as exc:
            self.notice.setText(str(exc))
        except pymysql.MySQLError as exc:
            number = exc.args[0] if exc.args else ''
            if number == 1045:
                self.notice.setText('MySQL отклонил подключение. Запустите Configure.exe для настройки.')
            else:
                self.notice.setText(f'Проверьте, запущен ли MySQL и создана ли база. Код: {number}.')
        except Exception as exc:
            unexpected(self, 'Не удалось подключиться', exc)
        else:
            self.db = db
            self.accept()


class BookingForm(QDialog):
    def __init__(self, owner, booking=None, bed_id=None, start=None):
        super().__init__(owner)
        self.owner, self.db = owner, owner.db
        self.ident = booking['id'] if booking else 0
        self.setWindowTitle('Бронирование')
        self.resize(800,600)
        layout = QVBoxLayout(self)
        layout.addWidget(title('Изменение брони' if self.ident else 'Новая бронь'))
        self.start = day(booking['arrival'] if booking else start)
        self.end = day(booking['departure'] if booking else getday(self.start)+timedelta(days=1))
        self.kind = combo(room_types(self.db))
        self.count = integer_input(1, 100, 1)
        layout.addLayout(row(QLabel('Заезд'),self.start,QLabel('Выезд'),self.end,None))
        layout.addLayout(row(self.kind,QLabel('Мест нужно'),self.count,btn('Найти свободные',self.refresh,True),None))
        layout.addWidget(txt('Отметьте койки и выберите отдельного гостя для каждой. Для целого номера используйте кнопку ниже.'))
        self.room = QComboBox()
        layout.addLayout(row(self.room,btn('Выбрать весь номер',self.select_room),None))
        self.table = Table(['Номер и место','Тип','Цена за ночь','Проживающий'])
        self.table.itemChanged.connect(self.update_total)
        layout.addWidget(self.table)
        self.summary = txt('')
        layout.addLayout(row(self.summary,None,btn('Добавить гостя',self.add_guest),
                             btn('Сохранить',self.save,True),btn('Отмена',self.reject)))
        self.guests = self.db.list_catalog('guests')
        self.selected = {}
        self.whole_rooms = set()
        previous_items = self.db.booking_items(self.ident) if self.ident else []
        self.saved_rates = {i['bed_id']:i['nightly_rate'] for i in previous_items}
        previous = {i['bed_id']:i['guest_id'] for i in previous_items}
        if bed_id:
            previous[bed_id] = 0
        if previous:
            self.count.setValue(len(previous))
        self.refresh(previous)

    def picked(self):
        return {ident:self.table.cellWidget(i,3).currentData() for i,ident in enumerate(self.selected)
                if self.table.item(i,0).checkState()==Qt.CheckState.Checked}

    def refresh(self, previous=None):
        previous = self.picked() if previous is None else previous
        start,end = getday(self.start),getday(self.end)
        if start<date.today() or end<=start:
            raise RuleError('Укажите заезд с сегодняшней даты и выезд позже заезда.')
        free = self.db.free_beds(start,end,self.ident)
        free = [dict(bed, nightly_rate=self.saved_rates.get(bed['id'],bed['nightly_rate'])) for bed in free]
        shown = [i for i in free if not self.kind.currentData() or i['type_id']==self.kind.currentData() or i['id'] in previous]
        self.selected = {i['id']:i for i in shown}
        self.found_interval = (start,end)
        with QSignalBlocker(self.table):
            self.table.clearContents()
            self.table.setRowCount(len(shown))
            guest_options = [('Выберите гостя',0)]+[(g['full_name']+' [#'+str(g['id'])+']',g['id']) for g in self.guests]
            for r,bed in enumerate(shown):
                item = QTableWidgetItem(f"{bed['number']} / {bed['label']}")
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if bed['id'] in previous else Qt.CheckState.Unchecked)
                self.table.setItem(r,0,item)
                self.table.setItem(r,1,QTableWidgetItem(bed['type_name']))
                self.table.setItem(r,2,QTableWidgetItem(display(bed['nightly_rate'])))
                guest = combo(guest_options)
                guest.setCurrentIndex(max(0,guest.findData(previous.get(bed['id'],0))))
                self.table.setCellWidget(r,3,guest)
        rooms = {bed['room_id']:bed['number'] for bed in shown}
        self.room.clear()
        fill_combo(self.room, [('Номер '+number, ident) for ident,number in rooms.items()])
        self.update_total()

    def update_total(self, *_):
        selected = self.picked()
        price = sum(self.selected[b]['nightly_rate'] for b in selected)
        nights = (getday(self.end)-getday(self.start)).days
        shown = len(self.selected)
        self.summary.setText(f'Доступно: {shown}. Выбрано: {len(selected)}. Ночей: {nights}. '
                             f'Сумма: {display(Decimal(max(0,nights))*price)} ₽.')

    def select_room(self):
        ident = self.room.currentData()
        if ident is None:
            raise RuleError('Нет подходящих номеров.')
        with self.db.cursor() as cur:
            beds = {i['id'] for i in self.db.beds(cur) if i['room_id']==ident}
        if not beds or not beds <= self.selected.keys():
            raise RuleError('В номере есть занятые или недоступные места.')
        self.whole_rooms.add(ident)
        for i,k in enumerate(self.selected):
            if k in beds:
                self.table.item(i,0).setCheckState(Qt.CheckState.Checked)
        self.count.setValue(len(self.picked()))

    def add_guest(self):
        old = self.picked()
        self.owner.edit_entry('guests',None)
        self.guests = self.db.list_catalog('guests')
        self.refresh(old)

    def save(self):
        assignments = self.picked()
        if len(assignments)!=self.count.value():
            raise RuleError('Число выбранных мест должно совпадать с полем «Мест нужно».')
        if 0 in assignments.values():
            raise RuleError('Выберите гостя для каждого места.')
        start,end = getday(self.start),getday(self.end)
        if (start,end)!=self.found_interval:
            raise RuleError('Даты изменились. Сначала найдите свободные места заново.')
        self.ident = self.db.save_booking(start,end,assignments,self.whole_rooms,self.ident)
        self.accept()


CATALOG_UI = {
    'guests': ('Гости',[('full_name','ФИО'),('birth_date','Дата рождения'),('passport','Паспорт'),('phone','Телефон'),('email','Почта')]),
    'room_types': ('Типы номеров',[('name','Название'),('nightly_rate','Цена за ночь')]),
    'rooms': ('Номера',[('number','Номер'),('floor','Этаж'),('room_type_id','Тип номера'),('maintenance','На обслуживании')]),
    'beds': ('Койки',[('room_id','Номер'),('label','Обозначение'),('maintenance','На обслуживании')]),
    'employees': ('Сотрудники',[('full_name','ФИО'),('login','Логин'),('role','Роль'),('active','Активен')]),
}


class Main(QMainWindow):
    def __init__(self, db):
        super().__init__()
        self.db = db
        self.logout = False
        self.admin = db.session.role=='admin'
        self.setWindowTitle('Хостел — бронирование')
        self.resize(1160,670)
        self.setMinimumSize(900,600)
        shell, layout = panel()
        self.setCentralWidget(shell)
        layout.addLayout(row(title('Хостел'),None,txt(db.session.name+'  |  '+ROLE[db.session.role]),
                             btn('Выйти',self.signout)))
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self.make_board()
        self.make_bookings()
        self.crud = {}
        self.make_catalog('guests')
        if self.admin:
            for name in ('room_types','rooms','beds','employees'):
                self.make_catalog(name)
            self.make_reports()
        self.tabs.currentChanged.connect(lambda _:checked(self,self.refresh_current))
        self.refresh_current()

    def signout(self):
        self.logout = True
        self.close()

    def make_board(self):
        p,v = panel()
        self.from_day = day()
        self.days = integer_input(3, 31, 14)
        self.board_type = QComboBox()
        v.addLayout(row(QLabel('С даты'),self.from_day,QLabel('Дней'),self.days,self.board_type,
                        btn('Обновить',self.load_board),None,
                        btn('Новая бронь',self.new_booking,True)))
        v.addWidget(txt('Зелёный — свободно, жёлтый — новая бронь, синий — подтверждено, фиолетовый — заселён, серый — обслуживание или завершение. Двойной щелчок открывает запись или форму брони.'))
        self.board_table = Table()
        self.board_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.board_table.cellDoubleClicked.connect(lambda r,c:checked(self,lambda:self.board_open(r,c)))
        v.addWidget(self.board_table)
        self.tabs.addTab(p,'Шахматка')

    def load_board(self):
        start = getday(self.from_day)
        span = self.days.value()
        fill_combo(self.board_type, room_types(self.db))
        beds, bookings = self.db.board(start,start+timedelta(days=span))
        records = {}
        for booking in bookings:
            first = max(start,booking['arrival'])
            last = min(start+timedelta(days=span),booking['departure'],booking['checked_out'] or booking['departure'])
            for offset in range((last-first).days):
                records[(booking['bed_id'],first+timedelta(days=offset))] = booking
        t = self.board_table
        t.setSortingEnabled(False)
        t.clearContents()
        t.setColumnCount(span+1)
        t.setHorizontalHeaderLabels(['Номер / койка']+[(start+timedelta(days=i)).strftime('%d.%m') for i in range(span)])
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        t.setColumnWidth(0,140)
        beds = [i for i in beds if not self.board_type.currentData() or i['type_id']==self.board_type.currentData()]
        t.setRowCount(len(beds))
        for r,bed in enumerate(beds):
            first = QTableWidgetItem(f"{bed['number']} / {bed['label']}")
            first.setToolTip(bed['type_name']+' • '+display(bed['nightly_rate'])+' ₽')
            t.setItem(r,0,first)
            for offset in range(span):
                dt = start+timedelta(days=offset)
                rec = records.get((bed['id'],dt))
                if rec:
                    status = rec['status']
                    text = f"#{rec['id']}"
                    colour = {'new':'#fbe4a0','staying':'#dac8f1','confirmed':'#bdd3fc','completed':'#dce2ed'}[status]
                    tip = rec['full_name']+' — '+STATUSES[status]
                else:
                    text,colour,tip = ('ТО','#e5e7ee','На обслуживании') if bed['blocked'] else ('','#dff2e7','Свободно')
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setBackground(QColor(colour))
                item.setToolTip(tip)
                item.setData(ID,(bed['id'],dt,rec['id'] if rec else 0,bed['blocked']))
                t.setItem(r,offset+1,item)
                t.setColumnWidth(offset+1,56)

    def board_open(self,r,c):
        if c==0:
            return
        bed,dt,ident,blocked = self.board_table.item(r,c).data(ID)
        if ident:
            self.find_id(ident)
        elif not blocked and dt>=date.today():
            self.new_booking(bed_id=bed,start=dt)

    def make_bookings(self):
        p,v = panel()
        self.search = line()
        self.search.setPlaceholderText('ФИО, телефон или № брони')
        self.status = combo([('Все статусы','')]+[(name,key) for key,name in STATUSES.items()])
        self.booking_type = QComboBox()
        self.limit_dates = QCheckBox('Период')
        self.booking_start = day()
        self.booking_end = day(date.today()+timedelta(days=14))
        v.addLayout(row(self.search,self.status,self.booking_type,None,btn('Новая бронь',self.new_booking,True)))
        v.addLayout(row(self.limit_dates,self.booking_start,self.booking_end,btn('Обновить',self.load_bookings),None))
        self.booking_table = Table(['№','Гости','Заезд','Выезд','Статус','Сумма, ₽','Внесено, ₽','К оплате, ₽'])
        v.addWidget(self.booking_table)
        v.addLayout(row(btn('Состав',self.view_items),
                        btn('Перенести',lambda:self.new_booking(self.chosen_booking())),
                        btn('Подтвердить бронь',lambda:self.set_status('confirmed')),
                        btn('Заселить',lambda:self.set_status('staying')),
                        btn('Отметить выезд',lambda:self.set_status('completed')),
                        btn('Отменить бронь',lambda:self.set_status('cancelled')),
                        btn('Оплаты и возвраты',self.payment_window),None))
        self.search_timer = delayed_refresh(self, self.load_bookings)
        for signal in (self.search.textChanged, self.status.currentIndexChanged,
                       self.booking_type.currentIndexChanged, self.limit_dates.toggled,
                       self.booking_start.dateChanged, self.booking_end.dateChanged):
            signal.connect(lambda _: self.search_timer.start())
        self.booking_page = p
        self.tabs.addTab(p,'Бронирования')

    def load_bookings(self):
        interval = None
        if self.limit_dates.isChecked():
            start,end=getday(self.booking_start),getday(self.booking_end)
            if end<start:
                raise RuleError('Конец периода раньше начала.')
            interval=(start,end+timedelta(days=1))
        rows = self.db.bookings(self.search.text(),self.status.currentData(),self.booking_type.currentData(),interval)
        self.booking_rows = {r['id']:r for r in rows}
        self.booking_table.fill([(r['id'],r['guest_names'],r['arrival'],r['departure'],STATUSES[r['status']],
                                  r['total'],r['paid'],r['due']) for r in rows],[r['id'] for r in rows])

    def find_id(self, ident):
        self.search.setText('#'+str(ident))
        self.status.setCurrentIndex(0)
        self.booking_type.setCurrentIndex(0)
        self.limit_dates.setChecked(False)
        self.tabs.setCurrentWidget(self.booking_page)
        for i in range(self.booking_table.rowCount()):
            if self.booking_table.item(i,0).data(ID)==ident:
                self.booking_table.selectRow(i)
                break

    def chosen_booking(self):
        return self.booking_rows[self.booking_table.selected()]

    def new_booking(self, booking=None, bed_id=None, start=None):
        if booking and booking['status'] not in ('new','confirmed'):
            raise RuleError('Перенос доступен только до заселения.')
        form=BookingForm(self,booking,bed_id,start)
        if form.exec():
            self.statusBar().showMessage(f'Бронь №{form.ident} сохранена',5000)
            self.refresh_current()

    def set_status(self, status):
        booking=self.chosen_booking()
        ident=booking['id']
        if status=='cancelled' and confirm(self,'Отмена брони',f'Отменить бронь №{ident}?') is False:
            return
        if status=='staying' and booking['status']=='confirmed' and booking['departure']<=date.today():
            departure=day(date.today()+timedelta(days=1))
            departure.setMinimumDate(QDate.currentDate().addDays(1))
            form=Form(self,'Уточнение даты выезда',[('Новая дата выезда',departure)],
                      lambda:self.db.change_status(ident,status,getday(departure)))
            if not form.exec():
                return
        else:
            self.db.change_status(ident,status)
        self.load_bookings()

    def view_items(self):
        booking=self.chosen_booking()
        items=self.db.booking_items(booking['id'])
        overview = txt(f"План: {display(booking['arrival'])} — {display(booking['departure'])}. "
                       f"Факт: {display(booking['checked_in']) or '—'} / {display(booking['checked_out']) or '—'}.")
        dlg, _, t = table_dialog(self, f"Бронь №{booking['id']}", (590,360),
                                 ['Номер','Койка','Гость','Цена за ночь, ₽'], overview)
        t.fill([(i['number'],i['label'],i['full_name'],i['nightly_rate']) for i in items])
        dlg.exec()

    def payment_window(self):
        ident=self.chosen_booking()['id']
        overview = txt('')
        dlg, v, t = table_dialog(self, f'Платежи по брони №{ident}', (750,420),
                                 ['№','Операция','Сумма, ₽','Способ','Дата','Сотрудник'], overview)
        def load():
            self.load_bookings()
            booking=self.booking_rows[ident]
            overview.setText(f"Стоимость: {display(booking['total'])} ₽. Внесено: {display(booking['paid'])} ₽. "
                             f"К оплате: {display(booking['due'])} ₽.")
            rs=self.db.payments(ident)
            t.fill([(i['id'],OPERATIONS[i['operation']],i['amount'],METHODS[i['method']],i['paid_at'],i['full_name'])
                    for i in rs],[i['id'] for i in rs])
        def add(operation):
            method=combo([(v,k) for k,v in METHODS.items()])
            amount = amount_input()
            when=day()
            form=Form(dlg,OPERATIONS[operation],[('Сумма, ₽',amount),('Способ',method),('Дата',when)],
                      lambda:self.db.payment(ident,operation,method.currentData(),Decimal(str(amount.value())),getday(when)))
            if form.exec():
                load()
        def remove():
            number=t.selected()
            if confirm(dlg,'Подтверждение',f'Удалить ошибочную операцию №{number}?'):
                self.db.delete_payment(number)
                load()
        v.addLayout(row(btn('Внести оплату',lambda:add('payment'),True),
                        btn('Записать возврат',lambda:add('refund')),
                        btn('Удалить ошибочную запись',remove),None))
        load()
        dlg.exec()

    def make_catalog(self, name):
        p,v=panel()
        label,fields=CATALOG_UI[name]
        search=line()
        if name=='guests':
            search.setPlaceholderText('ФИО, телефон или паспорт')
            v.addWidget(search)
        t=Table(['№']+[label for _,label in fields])
        v.addWidget(t)
        actions=[btn('Добавить',lambda:self.edit_entry(name,None),True),
                 btn('Изменить',lambda:self.edit_entry(name,t.selected())),
                 btn('Удалить',lambda:self.remove_entry(name,t.selected()))]
        if name=='guests':
            actions.append(btn('История гостя',lambda:self.history(t.selected())))
        v.addLayout(row(*actions,None))
        self.crud[name]=(p,t,search)
        self.tabs.addTab(p,label)
        if name == 'guests':
            timer = delayed_refresh(self, lambda: self.load_catalog(name))
            search.textChanged.connect(lambda _: timer.start())

    def load_catalog(self,name):
        _,table,search=self.crud[name]
        rows=self.db.list_catalog(name,search.text())
        names={}
        if name=='rooms':
            names={i['id']:i['name'] for i in self.db.list_catalog('room_types')}
        if name=='beds':
            names={i['id']:i['number'] for i in self.db.list_catalog('rooms')}
        def value(record,key):
            raw=record[key]
            if key in ('room_type_id','room_id'):
                return names.get(raw,raw)
            if key=='role':
                return ROLE[raw]
            if key in ('maintenance','active'):
                return bool(raw)
            return raw
        table.fill([(i['id'],*[value(i,k) for k,_ in CATALOG_UI[name][1]]) for i in rows],[i['id'] for i in rows])

    def edit_entry(self,name,ident):
        fields=CATALOG_UI[name][1]
        old=next((i for i in self.db.list_catalog(name) if i['id']==ident),{})
        if ident and not old:
            raise RuleError('Запись уже удалена.')
        fields = fields + ([('password','Пароль (пусто — оставить)')] if name=='employees' else [])
        read_fields = {}
        inputs = []
        for key,label in fields:
            val=old.get(key)
            if key=='birth_date':
                widget=day(val or date(2000,1,1))
                getter = widget.date
            elif key in ('maintenance','active'):
                widget=QCheckBox()
                widget.setChecked(bool(old.get(key,key=='active')))
                getter = widget.isChecked
            elif key=='floor':
                widget = integer_input(-10, 300, val if val is not None else 1)
                getter = widget.value
            elif key=='nightly_rate':
                widget = amount_input(val)
                getter = widget.value
            elif key in ('room_type_id','room_id','role'):
                options = ([(v,k) for k,v in ROLE.items()] if key=='role' else
                           [(i['name' if key=='room_type_id' else 'number'],i['id'])
                            for i in self.db.list_catalog('room_types' if key=='room_type_id' else 'rooms')])
                if not options:
                    raise RuleError('Сначала заполните связанный справочник.')
                widget=combo(options)
                widget.setCurrentIndex(max(0,widget.findData(val)))
                getter = widget.currentData
            else:
                limit={'passport':32,'phone':32,'email':120,'login':60,'number':20,'label':25,'name':80,'password':128}
                widget=line(val,limit.get(key,150),key=='password')
                getter = widget.text
            read_fields[key] = getter
            inputs.append((label,widget))

        def submit():
            data = {key: get() for key, get in read_fields.items()}
            for key, value in data.items():
                if key != 'password' and isinstance(value, str):
                    data[key] = value.strip()
                    if not data[key] and key not in ('phone','email'):
                        raise RuleError('Заполните обязательные поля.')
            if 'birth_date' in data:
                data['birth_date'] = data['birth_date'].toPyDate()
            if 'nightly_rate' in data:
                data['nightly_rate'] = Decimal(str(data['nightly_rate']))
            if name=='guests' and not (data['phone'] and data['email']):
                if confirm(self,'Контактные данные','Телефон или почта не указаны. Сохранить гостя?') is False:
                    raise RuleError('Добавьте недостающие контактные данные или подтвердите сохранение.')
            self.db.save_catalog(name,data,ident)
        if Form(self,'Изменить запись' if ident else 'Добавить запись',inputs,submit).exec():
            self.load_catalog(name)

    def remove_entry(self,name,ident):
        if confirm(self,'Удаление',f'Удалить запись №{ident}?'):
            self.db.delete_catalog(name,ident)
            self.load_catalog(name)

    def history(self,ident):
        dlg, _, t = table_dialog(self, 'История бронирований гостя', (640,350),
                                 ['№','Заезд','Выезд','Статус','Сумма, ₽'])
        t.fill([(i['id'],i['arrival'],i['departure'],STATUSES[i['status']],i['total'])
                for i in self.db.bookings(guest=ident)])
        dlg.exec()

    def make_reports(self):
        p,v=panel()
        self.report_start=day(date.today().replace(day=1))
        self.report_end=day()
        self.event_day=day()
        v.addLayout(row(QLabel('Период с'),self.report_start,QLabel('по'),self.report_end,
                        QLabel('Дата событий'),self.event_day,None,
                        btn('Сформировать',self.build_reports,True)))
        self.report_tabs=QTabWidget()
        v.addWidget(self.report_tabs)
        v.addLayout(row(btn('Экспорт CSV',lambda:self.export('csv')),
                        btn('Экспорт XLSX',lambda:self.export('xlsx')),None))
        self.tabs.addTab(p,'Отчёты')

    def build_reports(self):
        start=getday(self.report_start)
        end=getday(self.report_end)+timedelta(days=1)
        event_date=getday(self.event_day)
        capacity,occupied,money,cancels,events=self.db.reports(start,end,event_date)
        def occupancy(name, o,c):
            return (name,o,c,round(100*o/c,2) if c else '—')
        types=[occupancy(name,occupied.get(name,0),c) for name,c in capacity.items()]
        types.append(occupancy('Всего',sum(occupied.values()),sum(capacity.values())))
        pay_data=[(METHODS[x['method']],OPERATIONS[x['operation']],x['amount']) for x in money]
        for operation in OPERATIONS:
            pay_data.append(('Итого',OPERATIONS[operation],sum((x['amount'] for x in money if x['operation']==operation),Decimal('0'))))
        event_rows=[]
        for x in events:
            for key, label in [('arrival','Заезд по плану'),('departure','Выезд по плану'),
                               ('checked_in','Заезд фактически'),('checked_out','Выезд фактически')]:
                if x[key]==event_date and (x['status']!='cancelled' or key in ('checked_in','checked_out')):
                    event_rows.append((x['id'],label,event_date,STATUSES[x['status']]))
        n, c = cancels['all_count'], int(cancels['cancelled'])
        self.report_data=[
            ('Загрузка',['Тип','Занято койко-ночей','Доступно койко-ночей','Загрузка, %'],types),
            ('Заезды и выезды',['Бронь','Событие','Дата','Статус'],event_rows),
            ('Оплаты и возвраты',['Способ','Операция','Сумма, ₽'],pay_data),
            ('Отмены',['Броней','Отменено','Доля, %'],[(n,c,round(100*c/n,2) if n else '—')]),
        ]
        self.report_range=f'{display(start)} — {display(end-timedelta(days=1))}'
        self.report_tabs.clear()
        for name,headers,values in self.report_data:
            t=Table(headers)
            t.fill(values)
            self.report_tabs.addTab(t,name)

    def export(self,kind):
        self.build_reports()
        path,_=QFileDialog.getSaveFileName(self,'Сохранить отчёт','Отчёт_хостела.'+kind,f'{kind.upper()} (*.{kind})')
        if not path:
            return
        if not path.lower().endswith('.'+kind):
            path+='.'+kind
        def safe(value):
            return "'"+value if isinstance(value,str) and value.startswith(('=','+','-','@','\t','\r','\n')) else value
        if kind=='csv':
            with open(path,'w',encoding='utf-8-sig',newline='') as file:
                writer=csv.writer(file,delimiter=';')
                for name,headers,values in self.report_data:
                    writer.writerows(self.report_rows(name, headers, values, lambda cell: safe(display(cell))))
                    writer.writerow([])
        else:
            book=Workbook()
            book.remove(book.active)
            for name,headers,values in self.report_data:
                sheet=book.create_sheet(name)
                for rec in self.report_rows(name, headers, values, safe):
                    sheet.append(rec)
                for c in sheet[2]:
                    c.font=Font(bold=True,color='FFFFFF')
                    c.fill=PatternFill('solid',fgColor='264BA3')
                    sheet.column_dimensions[c.column_letter].width=max(16,len(c.value)+5)
                sheet.freeze_panes='A3'
            book.save(path)
        self.statusBar().showMessage('Отчёт сохранён',5000)

    def report_rows(self, name, headers, values, encode):
        yield [name, self.report_range]
        yield headers
        for record in values:
            yield [encode(cell) for cell in record]

    def refresh_current(self):
        page=self.tabs.currentWidget()
        index=self.tabs.currentIndex()
        if index==0:
            self.load_board()
        elif index==1:
            fill_combo(self.booking_type, room_types(self.db))
            self.load_bookings()
        else:
            for name,(catalog,*_) in self.crud.items():
                if page is catalog:
                    self.load_catalog(name)
                    break


def main():
    if sys.argv[1:] == ['--check-tls']:
        import ssl
        ssl.create_default_context()
        return 0
    app=QApplication(sys.argv)
    app.setStyle('Fusion')
    app.setStyleSheet(CSS)
    app.setQuitOnLastWindowClosed(False)
    sys.excepthook = lambda _, error, __: unexpected(app.activeWindow(), 'Непредвиденная ошибка', error)
    config = None
    while True:
        login = Login(config)
        if not login.exec():
            return 0
        db = login.db
        config = db.config
        window = checked(login, lambda: Main(db))
        if window is None:
            continue
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        window.destroyed.connect(app.quit)
        window.show()
        result = app.exec()
        db.close()
        db.session = None
        if not window.logout:
            return result


if __name__=='__main__':
    sys.exit(main())
