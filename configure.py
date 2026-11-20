from argparse import ArgumentParser
from getpass import getpass
from pathlib import Path
import re
import sys

import pymysql

from backend import hash_password
from connection_settings import save_config


def upgrade_schema(cur):
    cur.execute("SHOW COLUMNS FROM bookings LIKE 'status'")
    status = cur.fetchone()
    if status[4] != 'new':
        cur.execute("""ALTER TABLE bookings MODIFY status
                       ENUM('confirmed','staying','completed','cancelled','new') NOT NULL DEFAULT 'new'""")
    cur.execute("""SELECT tc.CONSTRAINT_NAME, cc.CHECK_CLAUSE
                   FROM information_schema.TABLE_CONSTRAINTS tc
                   JOIN information_schema.CHECK_CONSTRAINTS cc
                     USING (CONSTRAINT_SCHEMA, CONSTRAINT_NAME)
                   WHERE tc.TABLE_SCHEMA=DATABASE() AND tc.TABLE_NAME='payments'
                     AND tc.CONSTRAINT_TYPE='CHECK'""")
    for name, clause in cur.fetchall():
        if re.sub(r'[\s`()]', '', clause).lower() == 'amount>0':
            escaped = name.replace('`','``')
            cur.execute(f'''ALTER TABLE payments DROP CHECK `{escaped}`,
                          ADD CONSTRAINT payments_amount_nonnegative CHECK(amount >= 0)''')


def main():
    if sys.argv[1:] == ['--check-tls']:
        import ssl
        ssl.create_default_context()
        return
    parser = ArgumentParser(description='Настройка локальной базы хостела')
    parser.add_argument('--port', type=int, default=3306)
    parser.add_argument('--mysql-admin', default='root')
    parser.add_argument('--admin-login', default='admin')
    parser.add_argument('--reception-login', default='reception')
    parser.add_argument('--upgrade', action='store_true', help='обновить существующую базу')
    args = parser.parse_args()
    if not args.upgrade:
        if args.admin_login.casefold() == args.reception_login.casefold():
            parser.error('Для двух ролей нужны разные логины.')
        if any(not re.fullmatch(r'[A-Za-z0-9._-]{1,60}', login)
               for login in (args.admin_login, args.reception_login)):
            parser.error('Для логинов используйте до 60 латинских букв, цифр, точек, подчёркиваний и дефисов.')
    root_password = getpass('Пароль администратора MySQL: ')
    app_password = getpass('Пароль подключения MySQL для hostel_app: ')
    if not args.upgrade:
        if len(app_password) < 12:
            parser.error('Пароль MySQL должен содержать не менее 12 символов.')
        admin = hash_password(getpass(f'Пароль сотрудника {args.admin_login}: '))
        reception = hash_password(getpass(f'Пароль сотрудника {args.reception_login}: '))
    with pymysql.connect(host='127.0.0.1', port=args.port, user=args.mysql_admin, password=root_password,
                         charset='utf8mb4', autocommit=True, connect_timeout=4) as conn:
        with conn.cursor() as cur:
            if not args.upgrade:
                schema = Path(__file__).with_name('schema.sql').read_text(encoding='utf-8')
                for statement in schema.split(';'):
                    if statement.strip():
                        cur.execute(statement)
                cur.execute("CREATE USER IF NOT EXISTS 'hostel_app'@'localhost' IDENTIFIED BY %s",(app_password,))
            cur.execute('USE hostel_course')
            try:
                with pymysql.connect(host='127.0.0.1', port=args.port, user='hostel_app', password=app_password):
                    pass
            except pymysql.MySQLError as exc:
                raise ValueError('Не удалось войти в MySQL под hostel_app. Проверьте пароль и наличие учётной записи.') from exc
            cur.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON hostel_course.* TO 'hostel_app'@'localhost'")
            upgrade_schema(cur)
            if not args.upgrade:
                cur.executemany("""INSERT INTO employees(full_name,login,password_hash,role)
                               VALUES(%s,%s,%s,%s) ON DUPLICATE KEY UPDATE login=employees.login""", [
                    ('Администратор', args.admin_login, admin, 'admin'),
                    ('Сотрудник ресепшена', args.reception_login, reception, 'reception'),
                ])
    save_config(args.port, app_password)
    print('Подключение настроено. Откройте Hostel.exe и войдите под учётной записью сотрудника.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, pymysql.MySQLError) as exc:
        print(f'Настройка не завершена: {exc}', file=sys.stderr)
        sys.exit(1)
