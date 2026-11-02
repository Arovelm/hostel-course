from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import hashlib
import hmac
import secrets

import pymysql
from pymysql.cursors import DictCursor


class RuleError(ValueError):
    pass


def hash_password(password):
    if len(password) < 8:
        raise RuleError('Пароль должен содержать не менее 8 символов.')
    salt = secrets.token_bytes(16)
    key = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 600_000)
    return f'pbkdf2_sha256$600000${salt.hex()}${key.hex()}'


def valid_password(password, encoded):
    try:
        prefix, rounds, salt, digest = encoded.split('$')
        if prefix != 'pbkdf2_sha256' or rounds != '600000':
            return False
        key = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(key.hex(), digest)
    except (ValueError, TypeError):
        return False


@dataclass(frozen=True)
class Session:
    id: int
    name: str
    role: str


CATALOGS = {
    'guests': ('full_name', 'birth_date', 'passport', 'phone', 'email'),
    'room_types': ('name', 'nightly_rate'),
    'rooms': ('number', 'floor', 'room_type_id', 'maintenance'),
    'beds': ('room_id', 'label', 'maintenance'),
    'employees': ('full_name', 'login', 'password_hash', 'role', 'active'),
}
STATUSES = {
    'new': 'Новое', 'confirmed': 'Подтверждено', 'staying': 'Заселён',
    'completed': 'Завершено', 'cancelled': 'Отменено',
}
METHODS = {'cash': 'Наличные', 'card': 'Карта', 'transfer': 'Перевод'}
OPERATIONS = {'payment': 'Оплата', 'refund': 'Возврат'}


class Hostel:
    def __init__(self, **config):
        self.config = config
        self.session = None

        self.reader = None

    def close(self):
        if self.reader and self.reader.open:
            self.reader.close()
        self.reader = None

    def connect(self):
        return pymysql.connect(**self.config, charset='utf8mb4', cursorclass=DictCursor,
                               connect_timeout=3, read_timeout=8, write_timeout=8,
                               autocommit=False)

    @contextmanager
    def cursor(self, write=False, admin=False, anonymous=False):
        reuse = not write and not anonymous
        if reuse and self.reader:
            try:
                self.reader.ping(reconnect=False)
            except pymysql.MySQLError:
                self.close()
        conn = self.reader if reuse and self.reader else self.connect()
        if reuse:
            self.reader = conn
        try:
            with conn.cursor() as cur:
                if write:
                    cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                    cur.execute("SELECT GET_LOCK(CONCAT(DATABASE(), ':hostel_write'), 5) AS acquired")
                    if cur.fetchone()['acquired'] != 1:
                        raise RuleError('База занята. Повторите операцию.')
                if not anonymous:
                    if self.session is None:
                        raise RuleError('Войдите в систему.')
                    if write or admin:
                        cur.execute("SELECT role,active FROM employees WHERE id=%s", (self.session.id,))
                        employee = cur.fetchone()
                        if not employee or not employee['active'] or employee['role'] != self.session.role:
                            raise RuleError('Учётная запись изменилась. Выйдите и войдите снова.')
                    if admin and self.session.role != 'admin':
                        raise RuleError('Действие доступно администратору.')
                yield cur
            conn.commit()
        except Exception:
            if conn.open:
                conn.rollback()
            raise
        finally:
            if not reuse and conn.open:
                conn.close()

    def login(self, login, password):
        self.session = None
        with self.cursor(anonymous=True) as cur:
            cur.execute("SELECT id,full_name,role,password_hash FROM employees WHERE login=%s AND active=1",
                        (login.strip(),))
            employee = cur.fetchone()
        if not employee or not valid_password(password, employee['password_hash']):
            raise RuleError('Неверный логин или пароль.')
        self.session = Session(employee['id'], employee['full_name'], employee['role'])
        return self.session

    def list_catalog(self, table, search=''):
        fields = [f for f in CATALOGS[table] if f != 'password_hash']
        with self.cursor(admin=table == 'employees') as cur:
            if table == 'guests' and search.strip():
                q = '%' + search.strip() + '%'
                cur.execute("SELECT id,full_name,birth_date,passport,phone,email FROM guests "
                            "WHERE full_name LIKE %s OR phone LIKE %s OR passport LIKE %s ORDER BY full_name", (q,q,q))
            else:
                cur.execute(f"SELECT id,{','.join(fields)} FROM {table} ORDER BY id")
            return cur.fetchall()

    def save_catalog(self, table, data, ident=None):
        columns = list(CATALOGS[table])
        values = {k: data[k] for k in columns if k in data}
        if table == 'guests':
            values['passport'] = ''.join(values['passport'].split()).upper()
            if not values['full_name'].strip() or not values['passport'] or values['birth_date'] > date.today():
                raise RuleError('Проверьте ФИО, паспорт и дату рождения.')
        if table == 'employees' and data.get('password'):
            values['password_hash'] = hash_password(data['password'])
        if table == 'employees' and ident is None and 'password_hash' not in values:
            raise RuleError('Укажите пароль нового сотрудника.')
        with self.cursor(write=True, admin=table != 'guests') as cur:
            if table == 'employees' and ident == self.session.id and (
                    not values.get('active') or values.get('role') != 'admin'):
                raise RuleError('Нельзя отключить свою учётную запись или изменить её роль.')
            if table in ('beds','rooms') and ident:
                cur.execute(f"SELECT maintenance{',room_id' if table == 'beds' else ''} FROM {table} WHERE id=%s",(ident,))
                old = cur.fetchone()
                moving = table == 'beds' and old and values['room_id'] != old['room_id']
                if moving:
                    cur.execute('SELECT 1 FROM booking_beds WHERE bed_id=%s LIMIT 1',(ident,))
                    if cur.fetchone():
                        raise RuleError('Место с историей бронирований нельзя перенести в другой номер.')
                if values.get('maintenance') and old and not old['maintenance']:
                    col = 'bed.id' if table == 'beds' else 'bed.room_id'
                    cur.execute(f"SELECT 1 FROM booking_beds bb JOIN beds bed ON bed.id=bb.bed_id "
                                f"JOIN bookings b ON b.id=bb.booking_id WHERE {col}=%s "
                                "AND b.status IN ('new','confirmed','staying') AND b.departure>CURRENT_DATE LIMIT 1",(ident,))
                    if cur.fetchone():
                        raise RuleError('Сначала перенесите или отмените активные брони.')
            if ident is None:
                cur.execute(f"INSERT INTO {table} ({','.join(values)}) VALUES "
                            f"({','.join(['%s']*len(values))})", tuple(values.values()))
                return cur.lastrowid
            cur.execute(f"UPDATE {table} SET "+','.join(k+'=%s' for k in values)+" WHERE id=%s",
                        (*values.values(),ident))
            return ident

    def delete_catalog(self, table, ident):
        if table not in CATALOGS:
            raise RuleError('Неизвестный справочник.')
        with self.cursor(write=True, admin=table != 'guests') as cur:
            if table == 'employees' and ident == self.session.id:
                raise RuleError('Нельзя удалить собственную учётную запись.')
            cur.execute(f'DELETE FROM {table} WHERE id=%s',(ident,))

    def beds(self, cur):
        cur.execute("""SELECT bed.id,bed.room_id,bed.label,r.number,t.name AS type_name,
                       t.id AS type_id,t.nightly_rate, (bed.maintenance OR r.maintenance) AS blocked
                       FROM beds bed JOIN rooms r ON r.id=bed.room_id JOIN room_types t ON t.id=r.room_type_id
                       ORDER BY r.number,bed.label""")
        return cur.fetchall()

    def board(self, start, end):
        with self.cursor() as cur:
            beds = self.beds(cur)
            cur.execute("""SELECT bb.bed_id,b.id,g.full_name,b.arrival,b.departure,b.checked_out,b.status
                           FROM booking_beds bb JOIN bookings b ON b.id=bb.booking_id
                           JOIN guests g ON g.id=bb.guest_id
                           WHERE b.status!='cancelled' AND b.arrival<%s
                           AND LEAST(b.departure,COALESCE(b.checked_out,b.departure))>%s""",(end,start))
            return beds,cur.fetchall()

    def free_beds(self, start, end, exclude=0):
        with self.cursor() as cur:
            return self._free(cur,start,end,exclude)

    def _free(self, cur, start, end, exclude):
        beds = self.beds(cur)
        cur.execute("""SELECT bb.bed_id FROM booking_beds bb JOIN bookings b ON b.id=bb.booking_id
                       WHERE b.id!=%s AND b.status IN ('new','confirmed','staying')
                       AND b.arrival<%s AND b.departure>%s""",(exclude,end,start))
        occupied = {i['bed_id'] for i in cur.fetchall()}
        return [b for b in beds if not b['blocked'] and b['id'] not in occupied]

    def save_booking(self, start, end, assignments, whole_rooms=(), ident=0):
        if start < date.today() or end <= start:
            raise RuleError('Заезд должен быть не раньше сегодня, выезд — после даты заезда.')
        if not assignments or len(set(assignments.values())) != len(assignments):
            raise RuleError('Для каждого места выберите отдельного проживающего.')
        with self.cursor(write=True) as cur:
            paid = 0
            saved_rates = {}
            if ident:
                cur.execute("""SELECT b.status,v.paid FROM bookings b JOIN booking_balances v ON v.id=b.id
                               WHERE b.id=%s""",(ident,))
                old = cur.fetchone()
                if not old or old['status'] not in ('new','confirmed'):
                    raise RuleError('Перенос доступен для новой или подтверждённой брони.')
                paid = old['paid']
                cur.execute('SELECT bed_id,nightly_rate FROM booking_beds WHERE booking_id=%s',(ident,))
                saved_rates = {row['bed_id']:row['nightly_rate'] for row in cur.fetchall()}
            free = {b['id']:b for b in self._free(cur,start,end,ident)}
            if not set(assignments) <= free.keys():
                raise RuleError('Одно из выбранных мест занято или на обслуживании. Обновите список.')
            if whole_rooms:
                all_beds = self.beds(cur)
                for room in whole_rooms:
                    ids = {b['id'] for b in all_beds if b['room_id']==room}
                    if not ids or not ids <= set(assignments) or not ids <= free.keys():
                        raise RuleError('Для брони всего номера нужны все его места.')
            rates = {i:saved_rates.get(i,free[i]['nightly_rate']) for i in assignments}
            total = (end-start).days * sum(rates.values())
            if total < paid:
                raise RuleError('Новая цена меньше внесённой суммы. Сначала оформите возврат.')
            if ident:
                cur.execute('UPDATE bookings SET arrival=%s,departure=%s WHERE id=%s',(start,end,ident))
                cur.execute('DELETE FROM booking_beds WHERE booking_id=%s',(ident,))
            else:
                cur.execute('INSERT INTO bookings(created_by,arrival,departure) VALUES(%s,%s,%s)',
                            (self.session.id,start,end))
                ident = cur.lastrowid
            cur.executemany('INSERT INTO booking_beds(booking_id,bed_id,guest_id,nightly_rate) VALUES(%s,%s,%s,%s)',
                            [(ident,i,g,rates[i]) for i,g in assignments.items()])
            return ident

    def booking_items(self, ident):
        with self.cursor() as cur:
            cur.execute("""SELECT bb.bed_id,bb.guest_id,r.number,bed.label,g.full_name,bb.nightly_rate
                           FROM booking_beds bb JOIN guests g ON g.id=bb.guest_id JOIN beds bed ON bed.id=bb.bed_id
                           JOIN rooms r ON r.id=bed.room_id WHERE bb.booking_id=%s ORDER BY r.number,bed.label""",(ident,))
            return cur.fetchall()

    def bookings(self, search='', status='', room_type=0, interval=None, guest=0):
        where,params = [],[]
        if search.strip():
            like = '%'+search.strip().lstrip('#')+'%'
            where.append("""(CAST(b.id AS CHAR) LIKE %s OR EXISTS(SELECT 1 FROM booking_beds x
              JOIN guests g ON g.id=x.guest_id WHERE x.booking_id=b.id AND (g.full_name LIKE %s OR g.phone LIKE %s)))""")
            params.extend((like,like,like))
        if status:
            where.append('b.status=%s');params.append(status)
        if room_type:
            where.append("""EXISTS(SELECT 1 FROM booking_beds x JOIN beds z ON z.id=x.bed_id
              JOIN rooms r ON r.id=z.room_id WHERE x.booking_id=b.id AND r.room_type_id=%s)""");params.append(room_type)
        if interval:
            where.append('b.arrival<%s AND b.departure>%s');params.extend((interval[1],interval[0]))
        if guest:
            where.append('EXISTS(SELECT 1 FROM booking_beds x WHERE x.booking_id=b.id AND x.guest_id=%s)')
            params.append(guest)
        query = """SELECT b.id,b.arrival,b.departure,b.checked_in,b.checked_out,b.status,v.total,v.paid,
                   CASE WHEN b.status='cancelled' THEN 0 ELSE v.total-v.paid END AS due,
                   (SELECT GROUP_CONCAT(g.full_name ORDER BY g.full_name SEPARATOR ', ') FROM booking_beds x
                    JOIN guests g ON g.id=x.guest_id WHERE x.booking_id=b.id) AS guest_names
                   FROM bookings b JOIN booking_balances v ON v.id=b.id"""
        with self.cursor() as cur:
            cur.execute(query+(' WHERE '+' AND '.join(where) if where else '')+' ORDER BY b.arrival,b.id',params)
            return cur.fetchall()

    def change_status(self, ident, target, departure=None):
        with self.cursor(write=True) as cur:
            cur.execute('SELECT status,arrival,departure FROM bookings WHERE id=%s',(ident,))
            row = cur.fetchone()
            allowed = {'new': {'confirmed','cancelled'}, 'confirmed': {'staying','cancelled'}, 'staying': {'completed'}}
            if not row or target not in allowed.get(row['status'],set()):
                raise RuleError('Переход для текущего статуса недоступен.')
            if target == 'staying':
                today = date.today()
                if today < row['arrival']:
                    raise RuleError('Заселить гостя можно начиная с даты заезда.')
                if today >= row['departure']:
                    if departure is None or departure <= today:
                        raise RuleError('Плановая дата выезда прошла. Укажите новую дату выезда.')
                    cur.execute('SELECT bed_id FROM booking_beds WHERE booking_id=%s',(ident,))
                    assigned = {item['bed_id'] for item in cur.fetchall()}
                    free = {bed['id'] for bed in self._free(cur,today,departure,ident)}
                    if not assigned <= free:
                        raise RuleError('Места недоступны на новый период проживания.')
                else:
                    departure = row['departure']
                cur.execute('UPDATE bookings SET status=%s,checked_in=%s,departure=%s WHERE id=%s',
                            (target,today,departure,ident))
            elif target == 'completed':
                cur.execute("UPDATE bookings SET status=%s,checked_out=CURRENT_DATE WHERE id=%s",(target,ident))
            else:
                cur.execute('UPDATE bookings SET status=%s WHERE id=%s',(target,ident))

    def payments(self, ident):
        with self.cursor() as cur:
            cur.execute("""SELECT p.id,p.operation,p.amount,p.method,p.paid_at,e.full_name
                           FROM payments p JOIN employees e ON e.id=p.employee_id
                           WHERE booking_id=%s ORDER BY p.paid_at,p.id""",(ident,))
            return cur.fetchall()

    def payment(self, ident, operation, method, amount, paid_at):
        if operation not in OPERATIONS or method not in METHODS or not Decimal(0)<=amount or paid_at>date.today():
            raise RuleError('Проверьте сумму, способ и дату операции.')
        with self.cursor(write=True) as cur:
            cur.execute("""SELECT b.status,b.created_at,v.total,v.paid FROM bookings b
                           JOIN booking_balances v ON v.id=b.id WHERE b.id=%s""",(ident,))
            row = cur.fetchone()
            if not row or paid_at < row['created_at'].date():
                raise RuleError('Дата операции не может предшествовать оформлению брони.')
            if operation == 'payment' and (row['status']=='cancelled' or row['paid']+amount>row['total']):
                raise RuleError('Нельзя принимать оплату сверх суммы или по отменённой брони.')
            if operation == 'refund' and amount>row['paid']:
                raise RuleError('Возврат превышает фактически полученную сумму.')
            cur.execute("""INSERT INTO payments(booking_id,employee_id,operation,method,amount,paid_at)
                           VALUES(%s,%s,%s,%s,%s,%s)""",(ident,self.session.id,operation,method,amount,paid_at))

    def delete_payment(self, ident):
        with self.cursor(write=True) as cur:
            cur.execute("""SELECT p.operation,p.amount,v.paid,v.total FROM payments p
                           JOIN booking_balances v ON v.id=p.booking_id WHERE p.id=%s""",(ident,))
            row = cur.fetchone()
            if row is None:
                raise RuleError('Операция уже удалена.')
            paid = row['paid'] + row['amount'] * (-1 if row['operation']=='payment' else 1)
            if not 0 <= paid <= row['total']:
                raise RuleError('После удаления нарушится баланс брони.')
            cur.execute('DELETE FROM payments WHERE id=%s',(ident,))

    def reports(self, start, end, event_day):
        if end <= start:
            raise RuleError('Укажите корректный период.')
        with self.cursor(admin=True) as cur:
            cur.execute("""SELECT t.name,
                           COALESCE(SUM(NOT(r.maintenance OR bed.maintenance)),0)*%s AS capacity
                           FROM room_types t LEFT JOIN rooms r ON r.room_type_id=t.id
                           LEFT JOIN beds bed ON bed.room_id=r.id GROUP BY t.id,t.name""",((end-start).days,))
            capacity = {x['name']:int(x['capacity']) for x in cur.fetchall()}
            cur.execute("""SELECT t.name,SUM(GREATEST(0,DATEDIFF(
                             LEAST(%s,b.departure,COALESCE(b.checked_out,b.departure)),
                             GREATEST(%s,b.arrival)))) AS occupied
                           FROM booking_beds bb JOIN bookings b ON b.id=bb.booking_id JOIN beds bed ON bed.id=bb.bed_id
                           JOIN rooms r ON r.id=bed.room_id JOIN room_types t ON t.id=r.room_type_id
                           WHERE b.status!='cancelled' AND b.arrival<%s AND b.departure>%s
                             AND NOT (r.maintenance OR bed.maintenance) GROUP BY t.id,t.name""",(end,start,end,start))
            occupied = {x['name']:int(x['occupied']) for x in cur.fetchall()}
            cur.execute("""SELECT method,operation,SUM(amount) AS amount FROM payments
                           WHERE paid_at>=%s AND paid_at<%s GROUP BY method,operation""",(start,end))
            money = cur.fetchall()
            cur.execute("""SELECT COUNT(*) AS all_count,COALESCE(SUM(status='cancelled'),0) AS cancelled
                           FROM bookings WHERE arrival>=%s AND arrival<%s""",(start,end))
            cancellations = cur.fetchone()
            cur.execute("""SELECT id,status,arrival,departure,checked_in,checked_out FROM bookings
                           WHERE (status!='cancelled' AND (arrival=%s OR departure=%s))
                              OR checked_in=%s OR checked_out=%s ORDER BY id""",(event_day,)*4)
            events = cur.fetchall()
        return capacity,occupied,money,cancellations,events
