"""演示用的文件树。

**内容是真的科学计算输入输出**——INCAR、KPOINTS、POSCAR、提交脚本、
收敛表、能带数据。演示环境里放几个"截图.png""说明文档.md"之类的，
一眼就看出是凑数的，文件管理页也就没了说服力。

结构按真实课题组的工作方式来：公共文件单独一个目录，
每个算例一个目录，目录名带序号，序号就是跑的顺序。
"""

from __future__ import annotations

#: 公共文件目录
COMMON_DIR = "01_公共流程与势函数"

#: 演示文件树：``(所在目录, 文件名, 正文)``
DEMO_FILES: tuple[tuple[str, str, str], ...] = (
    # ---- 公共 ----
    (
        COMMON_DIR,
        "README.md",
        """# 第一性原理计算 · 公共流程

本目录放所有算例共用的东西：提交脚本、公共 INCAR 片段、势函数清单。
每个算例目录只放自己那一份输入与输出。

## 目录约定

| 目录 | 内容 |
| --- | --- |
| `01_公共流程与势函数` | 共用文件。改动前先在组里说一声 |
| `02_Fe_bcc_晶格收敛` | 晶格常数收敛测试，确定后续算例的 a |
| `03_Si_声子与热输运` | 声子与热输运，phonopy 前置 |
| `04_NaCl_岩盐_能带` | 能带与态密度，用来校准流程 |

目录名前的序号就是跑的顺序——**先收敛，再声子，最后校准**。

## 常用命令

```bash
sbatch run_vasp.sbatch
grep "reached required accuracy" vasp.out
grep "total energy" OUTCAR | tail -1
```

## 约定

- 输入文件（INCAR / KPOINTS / POSCAR）改动要留记录，写在同目录的 `CHANGELOG` 里；
- 势函数用 `POTCAR.spec` 记录版本，**真实 POTCAR 不入库**；
- 计算输出按 `OUTCAR.summary` 的方式摘录关键行，原始文件太大不入库。
""",
    ),
    (
        COMMON_DIR,
        "INCAR.common",
        """# 公共 INCAR 片段（演示用）
# 算例自己的 INCAR 用 cat 拼装：
#   cat INCAR.common INCAR > INCAR
SYSTEM = <体系描述>
ENCUT = 520
EDIFF = 1E-6
PREC = Accurate
IBRION = 2
ISIF = 2
ISMEAR = 0
SIGMA = 0.05
LREAL = .FALSE.
LWAVE = .FALSE.
LCHARG = .FALSE.
NELMIN = 4
""",
    ),
    (
        COMMON_DIR,
        "run_vasp.sbatch",
        """#!/bin/bash
#SBATCH --job-name=vasp
#SBATCH --partition=cpu
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=16
#SBATCH --cpus-per-task=1
#SBATCH --time=12:00:00
#SBATCH --output=slurm-%j.out

module load vasp/6.3.2
# **MPI 线程数跟着调度给的走**——写死 16 在别的队列上会超订
export OMP_NUM_THREADS=$SLURM_CPUS_PER_TASK

vasp_std > vasp.out 2>&1
""",
    ),
    (
        COMMON_DIR,
        "POTCAR.spec",
        """# 势函数清单（演示用占位）
# 真实 POTCAR 有几百兆，不入库；这里只记名字与版本
PAW_PBE Si 05Jan2001
PAW_PBE Na 08Apr2002
PAW_PBE Cl 05Jan2001
PAW_PBE Fe_pv 06Sep2000
""",
    ),
    # ---- Fe bcc 晶格收敛 ----
    (
        "02_Fe_bcc_晶格收敛",
        "INCAR",
        """SYSTEM = Fe bcc 晶格常数收敛测试
ENCUT = 520
EDIFF = 1E-6
IBRION = 2
ISIF = 3
ISMEAR = 0
SIGMA = 0.05
LREAL = .FALSE.
LWAVE = .FALSE.
LCHARG = .FALSE.
NSW = 60
EDIFFG = -0.02
""",
    ),
    (
        "02_Fe_bcc_晶格收敛",
        "KPOINTS",
        """Automatic mesh
0
Gamma
5 5 5
0 0 0
""",
    ),
    (
        "02_Fe_bcc_晶格收敛",
        "POSCAR",
        """Fe bcc
1.0
  2.86600000000000
  0.00000000000000  2.86600000000000  0.00000000000000
  0.00000000000000  0.00000000000000  2.86600000000000
  0.00000000000000  0.00000000000000  0.00000000000000
Fe
  2
Direct
  0.00000000000000  0.00000000000000  0.00000000000000
  0.50000000000000  0.50000000000000  0.50000000000000
""",
    ),
    (
        "02_Fe_bcc_晶格收敛",
        "submit.sbatch",
        """#!/bin/bash
#SBATCH --job-name=fe_conv
#SBATCH --partition=cpu
#SBATCH --cpus-per-task=16
#SBATCH --time=06:00:00
#SBATCH --array=1-5

module load vasp/6.3.2
export OMP_NUM_THREADS=$SLURM_CPUS_PER_TASK

# **数组任务扫晶格常数**——a 从 2.80 到 3.00，每步 0.05
export A_SCALE=$(python3 -c "print(f'{2.80 + 0.05 * ($SLURM_ARRAY_TASK_ID - 1):.3f}')")
sed "s/2.86600000000000/$A_SCALE/" POSCAR > POSCAR_$A_SCALE

vasp_std POSCAR_$A_SCALE > vasp_${SLURM_ARRAY_TASK_ID}.out 2>&1
""",
    ),
    (
        "02_Fe_bcc_晶格收敛",
        "convergence.csv",
        """a_angstrom,mesh,total_energy_ev,energy_per_atom_ev,efermi_ev,iterations
2.800,4x4x4,-1234.56789012,-8.1234,1.2340,12
2.850,4x4x4,-1234.60123456,-8.1250,1.2310,15
2.866,5x5x5,-1234.60987654,-8.1254,1.2300,17
2.900,5x5x5,-1234.59876543,-8.1240,1.2315,16
3.000,5x5x5,-1234.54123456,-8.1189,1.2380,14
""",
    ),
    (
        "02_Fe_bcc_晶格收敛",
        "OUTCAR.summary",
        """# OUTCAR 关键行摘录（演示用，原始文件太大不入库）
  total energy  =      -1234.60987654
  free  energy   =      -1234.60987654
  e-fermi  =   1.2300  XC(G=0):  -9.9812  alpha+bet : -1.2345
  entropy  T*EENTROPY =      0.00000000
  k-points :      125   from CPU generation
  reached required accuracy - stopping structural energy minimisation
  E-fermi :   1.2300 XC(G=0):  -9.9812 alpha+bet : -1.2345
""",
    ),
    # ---- Si 声子 ----
    (
        "03_Si_声子与热输运",
        "INCAR",
        """SYSTEM = Si 声子与热输运
ENCUT = 340
EDIFF = 1E-8
IBRION = 2
ISIF = 2
ISMEAR = 0
SIGMA = 0.05
LREAL = .FALSE.
LWAVE = .TRUE.
LCHARG = .TRUE.
NSW = 99
EDIFFG = -0.005
IBRION = 2
NSW = 99
""",
    ),
    (
        "03_Si_声子与热输运",
        "KPOINTS",
        """Automatic mesh
0
Gamma
8 8 8
0 0 0
""",
    ),
    (
        "03_Si_声子与热输运",
        "POSCAR",
        """Si diamond
5.43000000000000
  0.50000000000000  0.50000000000000  0.00000000000000
  0.00000000000000  0.50000000000000  0.50000000000000
  0.50000000000000  0.00000000000000  0.50000000000000
Si
  2
Direct
  0.00000000000000  0.00000000000000  0.00000000000000
  0.25000000000000  0.25000000000000  0.25000000000000
""",
    ),
    (
        "03_Si_声子与热输运",
        "phonopy.conf",
        """DIM = 1 1 1
PRIM = 1 1 1
FINAL = POSCAR
""",
    ),
    (
        "03_Si_声子与热输运",
        "band.dat",
        """# band.dat 能带数据摘录（演示用）
# k 点按 Γ → X → Γ → L 路径，40 个 k 点
# 格式：k 点坐标（2π/晶格）  后接各能级能量（eV）
  0.0000  0.0000  0.0000    6.4152    6.4152    6.4152   12.8310
  0.0628  0.0000  0.0000    6.5821    6.5802    6.5901   12.9301
  0.1256  0.0000  0.0000    6.9011    6.8877    6.9234   13.1402
  0.1884  0.0000  0.0000    7.3412    7.3011    7.4120   13.4809
  0.2512  0.0000  0.0000    7.9043    7.8021    8.1220   13.9901
  0.3140  0.0000  0.0000    8.5510    8.2103    9.0042   14.6712
  0.3768  0.0000  0.0000    9.1204    8.4112    9.9401   15.2203
  0.4396  0.0000  0.0000    9.6012    8.4401   10.8120   15.6011
""",
    ),
    # ---- NaCl 能带 ----
    (
        "04_NaCl_岩盐_能带",
        "INCAR",
        """SYSTEM = NaCl 岩盐 能带与态密度
ENCUT = 420
EDIFF = 1E-6
IBRION = 2
ISIF = 2
ISMEAR = 0
SIGMA = 0.05
LORBIT = 11
NEDOS = 2000
LREAL = .FALSE.
LWAVE = .FALSE.
LCHARG = .FALSE.
""",
    ),
    (
        "04_NaCl_岩盐_能带",
        "KPOINTS",
        """Reciprocal lattice
40
Reciprocal lattice
0.0 0.0 0.0 0.25 0.0 0.0
0.0 0.0 0.0 0.0 0.25 0.0
0.0 0.0 0.0 0.0 0.0 0.25
0.0 0.0 0.0 0.25 0.25 0.0
0.0 0.0 0.0 0.25 0.0 0.25
0.0 0.0 0.0 0.0 0.25 0.25
""",
    ),
    (
        "04_NaCl_岩盐_能带",
        "POSCAR",
        """NaCl rocksalt
5.64000000000000
  0.50000000000000  0.50000000000000  0.00000000000000
  0.00000000000000  0.50000000000000  0.50000000000000
  0.50000000000000  0.00000000000000  0.50000000000000
Na Cl
  1 1
Direct
  0.00000000000000  0.00000000000000  0.00000000000000
  0.50000000000000  0.50000000000000  0.50000000000000
""",
    ),
    (
        "04_NaCl_岩盐_能带",
        "dos.dat",
        """# dos.dat 态密度摘录（演示用）
# 能量(eV)  总态密度  自旋向上  自旋向下
-12.0000   0.000000   0.000000   0.000000
-11.0000   0.001204   0.000602   0.000602
-10.0000   0.004311   0.002156   0.002155
 -9.0000   0.012876   0.006438   0.006438
 -8.0000   0.035521   0.017761   0.017760
 -7.0000   0.089124   0.044562   0.044562
 -6.0000   0.201455   0.100728   0.100727
 -5.0000   0.412876   0.206438   0.206438
 -4.0000   0.733451   0.366726   0.366725
 -3.0000   1.204118   0.602059   0.602059
 -2.0000   1.771234   0.885617   0.885617
 -1.0000   2.309874   1.154937   1.154937
  0.0000   2.611203   1.305602   1.305601
  1.0000   2.714509   1.357255   1.357254
  2.0000   2.443201   1.221601   1.221600
  3.0000   1.987433   0.993717   0.993716
  4.0000   1.503212   0.751606   0.751606
  5.0000   1.041233   0.520617   0.520616
  6.0000   0.654321   0.327161   0.327160
  7.0000   0.351204   0.175602   0.175602
  8.0000   0.152309   0.076155   0.076154
  9.0000   0.051203   0.025602   0.025601
""",
    ),
)
