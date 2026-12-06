#!/usr/bin/env node
/**
 * services.json 的消费入口:dev/reset/seed 等 shell 脚本共用的单一服务清单。
 *
 * 子命令:
 *   dev     每行 name|port|health(dev.sh 启动与健康检查)
 *   ports   一行空格分隔的端口(reset-local.sh 运行中检测)
 *   dbs     每行一个数据库名(reset-local.sh 建库/删库)
 *   migrate 每行 name|envPrefix|database(有 alembic 的服务)
 *   port <name>  单个服务端口(seed-local.sh 拼 URL)
 *
 * 不在本文件里做 git/文件系统探测;清单就是唯一真源。
 */
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const manifest = JSON.parse(
  readFileSync(join(root, 'scripts', 'services.json'), 'utf8'),
);
const services = manifest.services;
const [command, ...args] = process.argv.slice(2);

switch (command) {
  case 'dev':
    for (const service of services) {
      console.log(`${service.name}|${service.port}|${service.health}`);
    }
    break;
  case 'ports':
    console.log(services.map((service) => service.port).join(' '));
    break;
  case 'dbs':
    for (const service of services) {
      if (service.database) console.log(service.database);
    }
    break;
  case 'migrate':
    for (const service of services) {
      if (service.alembic) {
        console.log(`${service.name}|${service.envPrefix}|${service.database}`);
      }
    }
    break;
  case 'port': {
    const service = services.find((item) => item.name === args[0]);
    if (!service) {
      console.error(`unknown service: ${args[0]}`);
      process.exit(1);
    }
    console.log(service.port);
    break;
  }
  default:
    console.error('usage: services.mjs dev|ports|dbs|migrate|port <name>');
    process.exit(2);
}
